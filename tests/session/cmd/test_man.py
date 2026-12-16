from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest
from virtualenv.info import fs_supports_symlink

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
    if sys.platform == "win32" and not fs_supports_symlink():
        pytest.skip("creating symlinks needs privileges on Windows")
    man_page: Final[Path] = tmp_path / "prefix" / "share" / "man" / "man1" / "tox.1"
    man_page.parent.mkdir(parents=True)
    man_page.touch()
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "prefix"))
    (home := tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("MANPATH", raising=False)
    mocker.patch(
        "tox.session.cmd.man.subprocess.run",
        autospec=True,
        return_value=subprocess.CompletedProcess(args=["man", "tox"], returncode=16),
    )
    return tox_project({"tox.toml": ""})


@pytest.mark.parametrize(
    ("manpath", "expected"),
    [
        pytest.param("{man}", "already includes", id="exact"),
        pytest.param(f"{{man}}{os.sep}", "already includes", id="trailing-separator"),
        pytest.param(f"~missing{os.pathsep}{{man}}", "already includes", id="after-unknown-user"),
        pytest.param("~/.local/share/man", "does not include", id="literal-tilde"),
        pytest.param("{man}-backup", "does not include", id="sibling"),
        pytest.param("", "does not include", id="empty"),
    ],
)
def test_manpath(man_project: ToxProject, monkeypatch: pytest.MonkeyPatch, manpath: str, expected: str) -> None:
    monkeypatch.setenv("MANPATH", manpath.format(man=Path.home() / ".local" / "share" / "man"))

    result = man_project.run("man")

    result.assert_success()
    assert f"MANPATH {expected} ~/.local/share/man" in result.out


def test_manpath_directory_link(man_project: ToxProject, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (alias := tmp_path / "manuals").symlink_to(Path.home() / ".local" / "share" / "man", target_is_directory=True)
    monkeypatch.setenv("MANPATH", str(alias))

    assert "MANPATH already includes ~/.local/share/man" in man_project.run("man").out


def test_man_existing_link_through_linked_prefix(
    man_project: ToxProject, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (prefix := tmp_path / "linked").symlink_to(sys.prefix, target_is_directory=True)
    monkeypatch.setattr(sys, "prefix", str(prefix))
    man_project.run("man").assert_success()

    result = man_project.run("man")

    result.assert_success()
    assert "✓ Symlink already exists:" in result.out


@pytest.mark.parametrize(
    "target",
    [
        pytest.param("missing", id="broken"),
        pytest.param("other", id="hard-link"),
        pytest.param("prefix/share/man/man1/tox.1/", id="trailing-slash"),
    ],
)
def test_man_conflicting_link(man_project: ToxProject, tmp_path: Path, target: str) -> None:
    (tmp_path / "other").hardlink_to(Path(sys.prefix) / "share" / "man" / "man1" / "tox.1")
    link = Path.home() / ".local" / "share" / "man" / "man1" / "tox.1"
    link.parent.mkdir(parents=True)
    link.symlink_to(f"{tmp_path}/{target}")

    result = man_project.run("man")

    assert result.code == 1
    assert f"File already exists: {link}" in result.out
