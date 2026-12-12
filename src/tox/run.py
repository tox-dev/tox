"""Main entry point for tox."""

from __future__ import annotations

__lazy_modules__ = [
    "faulthandler",
    "logging",
    "signal",
    "threading",
    f"{__spec__.parent}.config.cli.parse",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.report",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.session.state",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

import faulthandler
import logging
import os
import signal
import sys
import threading
import time
from contextlib import contextmanager
from typing import TYPE_CHECKING

from .config.cli.parse import get_options
from .report import HandledError, ToxHandler
from .session.state import State

if TYPE_CHECKING:
    from collections.abc import Generator, Sequence
    from types import FrameType


def run(args: Sequence[str] | None = None) -> None:
    """Run tox with the command line arguments, and exit the process with its outcome.

    :param args: the command line arguments, ``None`` to use those of the process

    :raises SystemExit: always, with the exit code of the run

    """
    try:
        with ToxHandler.patch_thread(), _terminate_as_interrupt():
            result = main(sys.argv[1:] if args is None else args)
    except Exception as exception:
        if isinstance(exception, HandledError):
            logging.error(  # ruff:ignore[error-instead-of-exception]  # expected error log
                "%s| %s", type(exception).__name__, exception
            )
            result = -2
        else:
            raise
    except KeyboardInterrupt:
        result = -2
    finally:
        if "_TOX_SHOW_THREAD" in os.environ:  # pragma: no cover  # setup not built by tests
            import threading  # pragma: no cover  # ruff:ignore[import-outside-top-level]  # avoids an import cycle

            for thread in threading.enumerate():  # pragma: no cover  # setup not built by tests
                print(thread)  # pragma: no cover  # ruff:ignore[print]  # terminal output
    raise SystemExit(result)


@contextmanager
def _terminate_as_interrupt() -> Generator[None, None, None]:
    # a SIGTERM (``kill``, a CI job abort, a service stop) tears the run down like Ctrl+C, so the commands are stopped
    # instead of being left running without tox, commands_post can run and the report and --result-json are written
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def _handler(signum: int, frame: FrameType | None) -> None:  # ruff: ignore[unused-function-argument]  # signal handler signature
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, _handler)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def main(args: Sequence[str]) -> int:
    """Run the command selected by the command line arguments.

    :param args: the command line arguments

    :returns: the exit code

    """
    state = setup_state(args)
    from .provision import provision  # ruff:ignore[import-outside-top-level]  # avoids an import cycle

    if (result := provision(state)) is not False:
        return result
    # internal access
    handler = state._options.cmd_handlers[state.conf.options.command]  # ruff:ignore[private-member-access]
    return handler(state)


def setup_state(args: Sequence[str]) -> State:
    """Setup the state object of this run.

    :param args: the command line arguments

    :returns: the state of this run

    """
    start = time.monotonic()
    # parse CLI arguments
    options = get_options(*args)
    options.parsed.start = start
    if options.parsed.exit_and_dump_after:
        # debug option that ends the process, not reached in tests
        faulthandler.dump_traceback_later(timeout=options.parsed.exit_and_dump_after, exit=True)  # pragma: no cover
    # build tox environment config objects
    return State(options, args)


__all__ = [
    "main",
    "run",
    "setup_state",
]
