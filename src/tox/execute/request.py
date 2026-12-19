"""Module declaring a command execution request."""

from __future__ import annotations

__lazy_modules__ = [
    "glob",
    "pathlib",
    "tox.util.redact",
]

import glob
import os
import sys
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self

from tox.util.redact import redact_argv
from tox.util.typing_compat import override

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence


class StdinSource(Enum):
    """Where the standard input of a command comes from."""

    OFF = 0  #: input disabled
    USER = 1  #: input via the standard input
    API = 2  #: input via programmatic access

    @staticmethod
    def user_only() -> StdinSource:
        """:returns: ``USER`` if the standard input is tty type else ``OFF``"""
        return StdinSource.USER if sys.stdin.isatty() else StdinSource.OFF


class EnvironmentDirectoryPattern(str):  # ruff:ignore[subclass-builtin]  # executors receive glob strings
    """A glob string for executor plugins that also records the environment directory it came from."""

    __slots__ = ("_directory",)

    _directory: Path

    def __new__(cls, directory: str) -> Self:
        pattern = super().__new__(cls, f"{glob.escape(directory)}{os.sep}*")
        pattern._directory = Path(directory)
        return pattern

    @override
    def __getnewargs__(self) -> tuple[str]:
        return (str(self._directory),)

    def contains(self, executable: str | None) -> bool:
        """:param executable: the path selected for execution, or ``None`` if lookup did not identify it

        :returns: whether the directory containing the executable belongs to this environment directory

        """
        if executable is None:
            return False
        parent = Path(executable).parent
        if parent == self._directory:
            return True
        if not parent.is_relative_to(self._directory):
            return False
        # Environment interpreters can be symlinks to a system installation. Check the directory holding the entry.
        try:
            return parent.resolve(strict=True).is_relative_to(self._directory.resolve(strict=True))
        except (OSError, RuntimeError):  # pathlib raises RuntimeError for symlink loops before Python 3.13
            return False


class ExecuteRequest:
    """Defines a commands execution request."""

    def __init__(  # ruff:ignore[too-many-parameters]  # public signature
        self,
        cmd: Sequence[str | Path],
        cwd: Path,
        env: dict[str, str],
        stdin: StdinSource,
        run_id: str,
        allow: list[str] | None = None,
        *,
        capture: bool = False,
        redactors: Sequence[Callable[[str], str]] = (),
    ) -> None:
        """Create a new execution request.

        :param cmd: the command to run
        :param cwd: the current working directory
        :param env: the environment variables
        :param stdin: the type of standard input allowed
        :param run_id: an id to identify this run
        :param allow: executable allowlist, or ``None`` to allow any command
        :param capture: capture output even when no-capture mode is enabled
        :param redactors: additional length-preserving masks for displayed arguments

        :raises ValueError: if the command is empty

        """
        if len(cmd) == 0:
            msg = "cannot execute an empty command"
            raise ValueError(msg)
        self.cmd: list[str] = [str(i) for i in cmd]  #: the command to run
        self.cwd = cwd  #: the working directory to use
        self.env = env  #: the environment variables to use
        self.stdin = stdin  #: the type of standard input interaction allowed
        self.run_id = run_id  #: an id to identify this run
        self.capture = capture
        self._redactors = redactors
        if allow is not None and "*" in allow:
            allow = None  # if we allow everything we can just disable the check
        self.allow = allow

    @override
    def __repr__(self) -> str:
        cmd: Final[list[str]] = self.redact_command(self.cmd)
        return f"{self.__class__.__name__}(cmd={cmd!r}, cwd={self.cwd!r}, env=..., stdin={self.stdin!r})"

    def redact_command(self, cmd: Sequence[str]) -> list[str]:
        """Mask the requested or resolved command for display.

        :param cmd: the command and its arguments

        :returns: the arguments with secrets masked

        """
        masked = redact_argv(cmd)
        for redact in self._redactors:
            for index, arg in enumerate(cmd):
                # Apply masks independently so a partial match cannot hide a longer one.
                if (display := redact(arg)) != arg:
                    pairs = zip(masked[index], display, strict=True)
                    masked[index] = "".join(left if left == right else "*" for left, right in pairs)
        return masked

    @property
    def shell_cmd(self) -> str:
        """The command to run as a shell command."""
        return self._shell_cmd(redact=False)

    def _shell_cmd(self, *, redact: bool) -> str:
        # Path turns a fused ``scheme://`` into ``scheme:/``, which the URL rule no longer matches.
        program: Final[str] = redact_argv(self.cmd[:1])[0] if redact else self.cmd[0]
        try:
            exe = str(Path(program).relative_to(self.cwd))
        except ValueError:
            exe = program
        cmd = [exe, *self.cmd[1:]]
        if redact:
            cmd = self.redact_command(cmd)
        return shell_cmd(cmd)

    @property
    def shell_cmd_redacted(self) -> str:
        """The command with URL userinfo and secret-looking inline flag values masked."""
        return self._shell_cmd(redact=True)


def shell_cmd(cmd: Sequence[str]) -> str:
    """Convert a command to the string a shell runs.

    :param cmd: the command and its arguments

    :returns: the command as a single string

    """
    if sys.platform == "win32":  # pragma: win32 cover
        from subprocess import list2cmdline  # ruff:ignore[import-outside-top-level]  # Windows quoting

        return list2cmdline(tuple(str(x) for x in cmd))
    # pragma: win32 no cover
    from shlex import quote as shlex_quote  # ruff:ignore[import-outside-top-level]  # POSIX quoting

    return " ".join(shlex_quote(str(x)) for x in cmd)


__all__ = [
    "EnvironmentDirectoryPattern",
    "ExecuteRequest",
    "StdinSource",
    "shell_cmd",
]
