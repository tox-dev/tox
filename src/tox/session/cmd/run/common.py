"""Shared run behavior."""  # simplint: ignore[catch-all-module]  # used across run commands

from __future__ import annotations

__lazy_modules__ = [
    "collections",
    "colorama",
    "concurrent.futures",
    "fnmatch",
    "pathlib",
    "signal",
    "threading",
    "tox.config.cli.parser",
    "tox.config.loader.str_convert",
    "tox.config.types",
    "tox.execute",
    "tox.journal",
    "tox.report",
    "tox.tox_env.errors",
    "tox.tox_env.python.pip.req.util",
    "tox.util.graph",
    "tox.util.path",
    "tox.util.venv_redirect",
    f"{__spec__.parent}.single",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

import logging
import os
import sys
import time
from argparse import Action, ArgumentError, ArgumentParser, ArgumentTypeError, Namespace
from collections import deque
from concurrent.futures import FIRST_COMPLETED, CancelledError, Future, ThreadPoolExecutor
from concurrent.futures import wait as wait_futures
from contextlib import ExitStack, contextmanager
from fnmatch import fnmatchcase
from pathlib import Path
from signal import SIGINT, SIGTERM, default_int_handler, signal
from threading import Event, Thread, current_thread, main_thread
from typing import TYPE_CHECKING, Any, ClassVar, Final, Literal, cast

from colorama import Fore

from tox.config.cli.parser import DEFAULT_VERBOSITY
from tox.config.loader.str_convert import StrConvert
from tox.config.types import EnvList
from tox.execute import Outcome
from tox.journal import write_journal
from tox.report import HandledError
from tox.tox_env.errors import Fail
from tox.tox_env.python.pip.req.util import url_to_path
from tox.util.graph import stable_topological_sort
from tox.util.path import ensure_private_work_dir
from tox.util.spinner import MISS_DURATION, Spinner
from tox.util.typing_compat import override
from tox.util.venv_redirect import normalize_venv_path, record_venv_redirect, venv_redirect_path

from .single import ToxEnvRunResult, run_one

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterator, Sequence
    from types import FrameType

    from tox.config.cli.parser import Parsed
    from tox.session.state import State
    from tox.tox_env.api import ToxEnv
    from tox.tox_env.runner import RunToxEnv


def env_run_create_flags(
    parser: ArgumentParser, mode: Literal["run", "run-parallel", "legacy", "devenv", "config", "depends", "exec"]
) -> None:
    """Add the flags that control how the environments of a run are created.

    :param parser: the parser to add the flags to
    :param mode: the command the flags are added for

    """
    if mode not in {"devenv", "depends"}:
        parser.add_argument(
            "-s",
            "--skip-missing-interpreters",
            default="config",
            metavar="v",
            nargs="?",
            action=SkipMissingInterpreterAction,
            help="don't fail tests for missing interpreters: {config,true,false} choice",
        )
    if mode not in {"devenv", "config", "depends"}:
        parser.add_argument(
            "-n",
            "--notest",
            dest="no_test",
            help="do not run the test commands",
            action="store_true",
        )
        parser.add_argument(
            "-b",
            "--pkg-only",
            "--sdistonly",
            action="store_true",
            help="only perform the packaging activity",
            dest="package_only",
        )
        parser.add_argument(
            "--installpkg",
            help="install a package from a local path or file: URI instead of packaging the project",
            default=None,
            of_type=str | None,
            action=InstallPackageAction,
            type=_install_package_path,
            dest="install_pkg",
        )
        parser.add_argument(
            "--fail-fast",
            action="store_true",
            default=False,
            dest="fail_fast",
            help="stop execution after the first environment failure",
        )
    if mode not in {"devenv", "depends"}:
        parser.add_argument(
            "--develop",
            action="store_true",
            help="install package in development mode",
            dest="develop",
        )
    if mode != "depends":
        parser.add_argument(
            "--no-recreate-pkg",
            dest="no_recreate_pkg",
            help="if recreate is set do not recreate packaging tox environment(s)",
            action="store_true",
        )
    if mode not in {"devenv", "config", "depends"}:
        parser.add_argument(
            "--skip-pkg-install",
            dest="skip_pkg_install",
            help="skip package installation for this run",
            action="store_true",
        )
        parser.add_argument(
            "--skip-env-install",
            dest="skip_env_install",
            help="skip dependency and package installation, reuse existing environment",
            action="store_true",
        )


class SkipMissingInterpreterAction(Action):
    """Set how missing interpreters are handled, from the value given to ``--skip-missing-interpreters``."""

    _warned: ClassVar[set[str]] = set()  # every sub-command parser holds a copy of this action

    @override
    def __call__(
        self,
        parser: ArgumentParser,
        namespace: Namespace,
        values: str | Sequence[Any] | None,
        option_string: str | None = None,
    ) -> None:
        value = "true" if values is None else values
        if value not in {"config", "true", "false"}:
            raise ArgumentError(self, f"value must be 'config', 'true', or 'false' (got {value!r})")
        setattr(namespace, self.dest, value)

    def normalize_default(self, value: str) -> str:
        """Check a default read from the environment variable or the user-level config file.

        :param value: the default read

        :returns: the value when it is ``config`` or a boolean, otherwise ``config``

        """
        if value == "config" or value.strip().lower() in StrConvert.VALID_BOOL:
            return value
        # an unusable environment variable or config file value is ignored, as one that fails conversion
        if value not in self._warned:
            self._warned.add(value)
            logging.warning("skip_missing_interpreters %r is neither 'config' nor a boolean, ignoring it", value)
        return "config"


class InstallPackageAction(Action):
    """Store the path of a package file given on the command line, after checking that it is a file."""

    @override
    def __call__(
        self,
        parser: ArgumentParser,
        namespace: Namespace,
        values: Path | str | Sequence[Any] | None,
        option_string: str | None = None,
    ) -> None:
        if isinstance(values, Path):
            path = values
        else:
            # A parser can register this action directly without the tox argument type.
            try:
                path = _install_package_path(cast("str", values))
            except ArgumentTypeError as exc:
                raise ArgumentError(self, str(exc)) from exc
        if not path.exists():
            raise ArgumentError(self, f"{path} does not exist")
        if not path.is_file():
            raise ArgumentError(self, f"{path} is not a file")
        setattr(namespace, self.dest, path)


def _install_package_path(value: str) -> Path:
    if not value:
        msg = "cannot be empty"
        raise ArgumentTypeError(msg)
    if "://" in value and not value.startswith("file:") and not Path(value).drive:
        msg = "expected a local path or file: URI"
        raise ArgumentTypeError(msg)
    try:
        return Path(url_to_path(value) if value.startswith("file:") else value).absolute()
    except ValueError as exc:
        raise ArgumentTypeError(str(exc)) from exc


_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)
_AFFINITY_UNAVAILABLE: Final[str] = "--cpus-per-worker requires Linux CPU affinity support"


def execute(  # keeps the signature
    state: State,
    max_workers: int | None,
    has_spinner: bool,  # ruff:ignore[boolean-annotated-positional-parameter]  # keeps the signature
    live: bool,  # ruff:ignore[boolean-annotated-positional-parameter]  # keeps the signature
) -> int:
    """Run the selected environments, with a limit on how many run at the same time.

    :param state: the state of the run
    :param max_workers: the maximum number of environments that run at the same time, ``None`` for no limit
    :param has_spinner: whether to show a spinner while the environments run
    :param live: whether to show the output of the environments as it is produced

    :returns: the exit code

    :raises HandledError: if the result JSON file cannot be written

    """
    interrupt, done = Event(), Event()
    results: list[ToxEnvRunResult] = []
    future_to_env: dict[Future[ToxEnvRunResult], ToxEnv] = {}
    state.envs.ensure_only_run_env_is_active()
    to_run_list: list[str] = list(state.envs.iter())
    for name in to_run_list:
        cast("RunToxEnv", state.envs[name]).mark_active()
    _venv_redirect_enabled(state, _env_dirs(state))  # reject a conflicting setting before any environment runs

    scheduler_error: list[BaseException] = []

    def _run_thread(handlers: ExitStack) -> None:
        spinner = _ToxSpinner(has_spinner, state, len(to_run_list))
        thread = Thread(
            target=_queue_and_wait,
            name="tox-interrupt",
            args=(
                state,
                to_run_list,
                results,
                future_to_env,
                interrupt,
                done,
                max_workers,
                spinner,
                live,
                scheduler_error,
            ),
        )
        if current_thread() is main_thread():
            handlers.callback(signal, SIGTERM, signal(SIGTERM, default_int_handler))
        thread.start()
        try:
            while thread.is_alive():
                thread.join(timeout=1)
        except KeyboardInterrupt:
            spinner.print_report = False
            _tear_down_after_interrupt(future_to_env, interrupt, done, handlers)
            thread.join()

    run_finished = False
    with ExitStack() as handlers:
        try:
            _run_thread(handlers)
            if scheduler_error:
                raise scheduler_error[0]
            run_finished = True
        finally:
            exit_code, journal_error = _finalize_run(state, results, to_run_list, run_finished=run_finished)
    if journal_error is not None:
        msg = f"could not write --result-json to {state.conf.options.result_json}: {journal_error}"
        raise HandledError(msg) from journal_error
    return exit_code


def _venv_redirect_enabled(state: State, env_dirs: dict[str, Path]) -> bool:
    redirect = venv_redirect_path(state.conf.core.get("tox_root", Path))
    at_redirect = [name for name, env_dir in env_dirs.items() if normalize_venv_path(env_dir) == redirect]
    if (setting := state.conf.core.get_optional("venv_redirect", bool)) is None:
        return not at_redirect  # unset: an environment living at .venv is the project's .venv
    if setting and at_redirect:
        msg = (
            f"venv_redirect is true, but tox environment {at_redirect[0]} lives at {redirect}, where the redirect file"
            " goes; set venv_redirect to false or leave it unset"
        )
        raise HandledError(msg)
    return setting


def _env_dirs(state: State) -> dict[str, Path]:
    return {name: state.envs[name].env_dir for name in state.envs.iter(only_active=False)}


class _ToxSpinner(Spinner):
    def __init__(  # keeps the signature
        self,
        enabled: bool,  # ruff:ignore[boolean-annotated-positional-parameter]  # keeps the signature
        state: State,
        total: int,  # keeps the signature
    ) -> None:
        stream = state._options.log_handler.stdout  # ruff:ignore[private-member-access]  # internal access
        super().__init__(
            # animation frames and erase sequences belong to an interactive terminal, never to redirected output
            enabled=enabled and stream.isatty(),
            colored=state.conf.options.is_colored,
            stream=stream,
            total=total,
        )

    def update_spinner(  # keeps the signature
        self,
        result: ToxEnvRunResult,
        success: bool,  # ruff:ignore[boolean-annotated-positional-parameter]  # keeps the signature
    ) -> None:
        ((self.skip if result.skipped else self.succeed) if success else self.fail)(result.name)


def _queue_and_wait(  # ruff:ignore[too-many-parameters]  # public signature
    state: State,
    to_run_list: list[str],
    results: list[ToxEnvRunResult],
    future_to_env: dict[Future[ToxEnvRunResult], ToxEnv],
    interrupt: Event,
    done: Event,
    max_workers: int | None,
    spinner: _ToxSpinner,
    live: bool,  # ruff:ignore[boolean-annotated-positional-parameter]  # keeps the signature
    error: list[BaseException],
) -> None:
    try:
        try:
            # an unbounded pool (-p all) sizes to the selection; keep at least one worker so an empty
            # selection does not raise ValueError from ThreadPoolExecutor
            workers = max(1, len(to_run_list)) if max_workers is None else max_workers
            stopped = _do_queue_and_wait(state, to_run_list, results, future_to_env, interrupt, workers, spinner, live)
            if stopped and not interrupt.is_set() and state.conf.options.result_json is not None:
                # Environments never queued have no future to report their result.
                for name in set(to_run_list).difference(result.name for result in results):
                    _record_result(state.envs[name], _skipped_result(name))
        except BaseException as exception:  # ruff:ignore[catch-exception-or-base-exception] # re-raised in the main thread
            error.append(exception)
    finally:
        try:
            for name in to_run_list:
                _tear_down(state.envs[name])
        finally:
            done.set()


def _do_queue_and_wait(  # ruff:ignore[too-many-parameters]  # public signature
    state: State,
    to_run_list: list[str],
    results: list[ToxEnvRunResult],
    future_to_env: dict[Future[ToxEnvRunResult], ToxEnv],
    interrupt: Event,
    max_workers: int,
    spinner: _ToxSpinner,
    live: bool,  # ruff:ignore[boolean-annotated-positional-parameter]  # keeps the signature
) -> bool:
    options = state._options  # ruff:ignore[private-member-access]  # internal access
    cpu_groups = _worker_cpu_groups(options.parsed, max_workers)
    if cpu_groups is not None:
        max_workers = len(cpu_groups)
    with spinner:
        completed: set[str] = set()
        envs_to_run_generator = _ready_to_run_envs(state, to_run_list, completed)

        def _run(tox_env: RunToxEnv) -> ToxEnvRunResult:
            spinner.add(tox_env.conf.name)
            with _pin_worker(cpu_groups):
                return run_one(
                    tox_env,
                    options.parsed.no_test or options.parsed.package_only,
                    suspend_display=live is False,
                )

        env_list: list[str] = []
        stop_scheduling = False
        fail_fast_enabled = options.parsed.fail_fast or any(
            cast("RunToxEnv", state.envs[env]).conf["fail_fast"] for env in to_run_list
        )
        with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="tox-driver") as executor:
            while True:
                envs_to_queue = _envs_to_queue(
                    env_list, sequential_fail_fast=max_workers == 1 and fail_fast_enabled, interrupt=interrupt
                )
                _queue_envs(
                    envs_to_queue, state, interrupt, lambda tox_env: executor.submit(_run, tox_env), future_to_env
                )
                env_list = env_list[len(envs_to_queue) :]

                if not future_to_env:
                    result: ToxEnvRunResult | None = None
                else:
                    finished, _ = wait_futures(future_to_env, return_when=FIRST_COMPLETED)
                    result = _collect_completed(future_to_env, finished.pop(), interrupt)
                    results.append(result)
                    completed.add(result.name)
                    if _stops_scheduling(result, fail_fast=options.parsed.fail_fast):
                        # stop scheduling new work but let running environments finish: only a user interrupt
                        # abandons them (cancel only stops futures the executor has not started yet)
                        stop_scheduling = True
                        env_list = []
                        _cancel_pending(future_to_env)

                if not interrupt.is_set() and not stop_scheduling and not env_list:
                    env_list = next(envs_to_run_generator, [])
                # if nothing running and nothing more to run we're done
                final_run = not env_list and not future_to_env
                if final_run:  # disable report on final env
                    spinner.print_report = False
                if result is not None:
                    _handle_one_run_done(result, spinner, state, live)
                if final_run:
                    break

    return stop_scheduling


def _worker_cpu_groups(options: Parsed, max_workers: int) -> deque[list[int]] | None:
    if (size := getattr(options, "cpus_per_worker", None)) is None:
        return None
    if options.parallel == 0:
        msg = "--cpus-per-worker requires parallel mode (-p)"
        raise HandledError(msg)
    if size < 1:
        msg = "--cpus-per-worker must be a positive integer"
        raise HandledError(msg)
    if sys.platform != "linux" or not hasattr(os, "sched_getaffinity"):
        raise HandledError(_AFFINITY_UNAVAILABLE)
    try:
        cpus = sorted(os.sched_getaffinity(0))
    except OSError as exception:
        msg = f"could not read CPU affinity: {exception}"
        raise HandledError(msg) from exception
    if size > len(cpus):
        msg = f"--cpus-per-worker requests {size} CPUs, but only {len(cpus)} are available"
        raise HandledError(msg)
    workers = min(max_workers, len(cpus) // size)
    return deque(cpus[start : start + size] for start in range(0, workers * size, size))


def _ready_to_run_envs(state: State, to_run: list[str], completed: set[str]) -> Iterator[list[str]]:
    # Generate tox environments ready to run.
    order, todo = run_order(state, to_run)
    while order:
        ready_to_run: list[str] = []
        new_order: list[str] = []
        for env in order:  # collect next batch of ready to run
            if todo[env] - completed:
                new_order.append(env)
            else:
                ready_to_run.append(env)
        order = new_order
        yield ready_to_run


def run_order(state: State, to_run: list[str]) -> tuple[list[str], dict[str, set[str]]]:
    """Compute the order in which the environments run, so that the environments they depend on run first.

    :param state: the state of the run
    :param to_run: the names of the environments to run

    :returns: the order of the environments, and the environments each one depends on

    :raises tox.report.HandledError: when the environments depend on each other in a cycle

    """
    to_run_set = set(to_run)
    todo: dict[str, set[str]] = {}
    for env in to_run:
        depends = set(cast("RunToxEnv", state.envs[env]).conf.get("depends", EnvList).envs)
        matches = depends & to_run_set
        for pattern in depends - matches:
            matches.update(name for name in to_run_set if fnmatchcase(name, pattern))
        matches.discard(env)
        todo[env] = matches
    try:
        order = stable_topological_sort(todo)
    except ValueError as exception:
        msg = f"circular dependency detected between environments: {exception}"
        raise HandledError(msg) from exception
    return order, todo


@contextmanager
def _pin_worker(groups: deque[list[int]] | None) -> Generator[None, None, None]:
    if groups is None:
        yield
        return
    if not hasattr(os, "sched_setaffinity"):
        raise HandledError(_AFFINITY_UNAVAILABLE)
    cpus = groups.popleft()
    try:
        try:
            # On Linux pid 0 pins only this pool thread. Its child processes inherit the mask across exec.
            os.sched_setaffinity(0, cpus)
        except OSError as exception:
            msg = f"could not set CPU affinity: {exception}"
            raise HandledError(msg) from exception
        yield
    finally:
        groups.append(cpus)


def _envs_to_queue(env_list: list[str], *, sequential_fail_fast: bool, interrupt: Event) -> list[str]:
    return env_list[:1] if sequential_fail_fast and not interrupt.is_set() else env_list


def _queue_envs(
    envs: list[str],
    state: State,
    interrupt: Event,
    submit: Callable[[RunToxEnv], Future[ToxEnvRunResult]],
    future_to_env: dict[Future[ToxEnvRunResult], ToxEnv],
) -> None:
    for env in envs:  # queue all available (or one at a time if sequential + fail-fast)
        tox_env_to_run = cast("RunToxEnv", state.envs[env])
        # queue the rest as failed upfront once interrupted
        future = _interrupted_future(tox_env_to_run, env) if interrupt.is_set() else submit(tox_env_to_run)
        future_to_env[future] = tox_env_to_run


def _interrupted_future(tox_env: RunToxEnv, name: str) -> Future[ToxEnvRunResult]:
    tox_env.teardown()
    future: Future[ToxEnvRunResult] = Future()
    future.set_result(ToxEnvRunResult(name=name, skipped=False, code=-2, outcomes=[], duration=MISS_DURATION))
    return future


def _collect_completed(
    future_to_env: dict[Future[ToxEnvRunResult], ToxEnv],
    completed_future: Future[ToxEnvRunResult],
    interrupt: Event,
) -> ToxEnvRunResult:
    tox_env_done = future_to_env.pop(completed_future)
    try:
        result = completed_future.result()
    except CancelledError:
        tox_env_done.teardown()
        was_interrupted = interrupt.is_set()
        return ToxEnvRunResult(
            name=tox_env_done.conf.name,
            skipped=not was_interrupted,
            code=-3 if was_interrupted else -2,
            outcomes=[],
            duration=MISS_DURATION,
        )
    else:
        # A child can handle SIGINT and exit cleanly even though the environment did not finish.
        if tox_env_done.interrupt_requested and result.code == Outcome.OK:
            return result._replace(code=-2)
        return result


def _stops_scheduling(result: ToxEnvRunResult, *, fail_fast: bool) -> bool:
    return (
        result.code != Outcome.OK
        and not result.skipped
        and not result.ignore_outcome
        and (fail_fast or result.fail_fast)
    )


def _cancel_pending(future_to_env: dict[Future[ToxEnvRunResult], ToxEnv]) -> None:
    for pending_future in list(future_to_env.keys()):
        pending_future.cancel()


def _handle_one_run_done(
    result: ToxEnvRunResult,
    spinner: _ToxSpinner,
    state: State,
    live: bool,  # ruff:ignore[boolean-annotated-positional-parameter]  # keeps the signature
) -> None:
    success = result.code == Outcome.OK
    spinner.update_spinner(result, success)
    tox_env = cast("RunToxEnv", state.envs[result.name])
    _record_result(tox_env, result)
    if live is False and state.conf.options.parallel_live is False:  # teardown background run
        out_err = tox_env.close_and_read_out_err()  # sync writes from buffer to stdout/stderr
        pkg_out_err_list = []
        for package_env in tox_env.package_envs:
            pkg_out_err = package_env.close_and_read_out_err()
            if pkg_out_err is not None:  # pragma: no branch  # other outcome untested
                pkg_out_err_list.append(pkg_out_err)
        if not success or tox_env.conf["parallel_show_output"] or state.conf.options.list_dependencies:
            for pkg_out_err in pkg_out_err_list:
                # internal access, not reached in tests
                state._options.log_handler.write_out_err(pkg_out_err)  # pragma: no cover  # ruff:ignore[private-member-access]
            if out_err is not None:  # pragma: no branch # first show package build
                state._options.log_handler.write_out_err(  # ruff:ignore[private-member-access]  # internal access
                    out_err
                )


def _record_result(tox_env: ToxEnv, result: ToxEnvRunResult) -> None:
    if tox_env.journal:
        tox_env.journal["result"] = {
            "success": result.code == Outcome.OK,
            "exit_code": result.code,
            "duration": result.duration,
            "skipped": result.skipped,
        }


def _skipped_result(name: str) -> ToxEnvRunResult:
    return ToxEnvRunResult(name=name, skipped=True, code=-2, outcomes=[], duration=MISS_DURATION)


def _tear_down(tox_env: ToxEnv) -> None:
    try:
        tox_env.teardown()
    except (Fail, OSError):  # one environment failing to clean up must not leak the others' resources
        _LOGGER.warning("failed to tear down environment %s", tox_env.conf.name, exc_info=True)


def _tear_down_after_interrupt(
    future_to_env: dict[Future[ToxEnvRunResult], ToxEnv], interrupt: Event, done: Event, handlers: ExitStack
) -> None:
    requested = 1

    def _force_stop(_signum: int, _frame: FrameType | None) -> None:
        # Interrupting a subprocess here could reenter its wait lock.
        nonlocal requested
        requested = 2

    handlers.callback(signal, SIGINT, signal(SIGINT, _force_stop))
    handlers.callback(signal, SIGTERM, signal(SIGTERM, _force_stop))
    _LOGGER.error("[%s] KeyboardInterrupt - teardown started", os.getpid())
    interrupt.set()
    # A worker can start before the scheduler registers its future. Check for late arrivals until it exits.
    delivered: dict[Future[ToxEnvRunResult], int] = {}
    while True:
        for future, tox_env in reversed(list(future_to_env.items())):
            count = delivered.get(future, 0)
            while count < requested and not future.cancel() and not future.done():
                tox_env.interrupt()
                count += 1
                delivered[future] = count
        if done.wait(timeout=0.05):
            return


def _finalize_run(
    state: State, results: list[ToxEnvRunResult], to_run_list: list[str], *, run_finished: bool
) -> tuple[int, OSError | None]:
    ordered_results = _order_results(state, results, to_run_list)
    journal_error: OSError | None = None
    try:
        if (result_json := state.conf.options.result_json) is not None:
            # a run that skips every environment has not created the work directory yet
            ensure_private_work_dir(Path(result_json), state.conf.core["work_dir"])
        write_journal(
            result_json,
            state._journal,  # ruff:ignore[private-member-access]  # session journal
        )
    except OSError as exception:
        journal_error = exception
    report_finished = False
    try:
        _record_venv_redirect(state)
        _warn_unused_config(state)
        exit_code = _report(
            state.conf.options,
            ordered_results,
            journal_failed=journal_error is not None,
            fail_fast=state.conf.options.fail_fast
            or any(cast("RunToxEnv", state.envs[env]).conf["fail_fast"] for env in to_run_list),
        )
        report_finished = True
    finally:
        if journal_error is not None and not (run_finished and report_finished):
            _LOGGER.error(  # keep the pending run error
                "could not write --result-json to %s: %s", state.conf.options.result_json, journal_error
            )
    return exit_code, journal_error


def _order_results(state: State, results: list[ToxEnvRunResult], to_run_list: list[str]) -> list[ToxEnvRunResult]:
    name_to_run = {r.name: r for r in results}
    ordered = [name_to_run.get(env) or _skipped_result(env) for env in to_run_list]
    # add results for unavailable environments
    ordered.extend(
        ToxEnvRunResult(name=env_name, skipped=False, code=0, outcomes=[], duration=MISS_DURATION, unavailable=True)
        for env_name in state.envs.unavailable_envs()
        if env_name not in name_to_run
    )
    return ordered


def _record_venv_redirect(state: State) -> None:
    env_dirs = _env_dirs(state)
    if not _venv_redirect_enabled(state, env_dirs) or (target := _venv_redirect_target(state, env_dirs)) is None:
        return
    core = state.conf.core
    work_dir = normalize_venv_path(core.get("work_dir", Path))
    ours = {normalize_venv_path(path) for path in env_dirs.values()}
    record_venv_redirect(core.get("tox_root", Path), target, lambda path: path in ours or path.is_relative_to(work_dir))


def _venv_redirect_target(state: State, env_dirs: dict[str, Path]) -> Path | None:
    # the pick depends on the configuration alone, so it stays the same whichever environments ran
    if (pinned := state.conf.core.get_optional("venv_redirect_env", str)) is not None and pinned not in env_dirs:
        _LOGGER.warning("venv_redirect_env names %s, which is not a tox environment", pinned)
        return None
    develop = next((name for name in env_dirs if _installs_develop(state.envs[name])), None)
    name = pinned or ("dev" if "dev" in env_dirs else develop)
    if name is None or not state.envs[name].setup_complete:
        return None
    return env_dirs[name] if (env_dirs[name] / "pyvenv.cfg").exists() else None


def _installs_develop(env: ToxEnv) -> bool:
    return "package" in env.conf and env.conf["package"] in {"editable", "editable-legacy"}


def _warn_unused_config(state: State) -> None:
    if state.conf.options.verbosity <= DEFAULT_VERBOSITY:
        return
    is_colored = state.conf.options.is_colored
    for name in state.envs.iter():
        if unused := state.envs[name].conf.unused():
            _print_unused(is_colored, f"[testenv:{name}]", unused)
    if unused := state.conf.core.unused():
        _print_unused(is_colored, "[tox]", unused)


def _print_unused(  # keeps the signature
    is_colored: bool,  # ruff:ignore[boolean-annotated-positional-parameter]  # keeps the signature
    section: str,
    unused: list[str],  # keeps the signature
) -> None:
    msg = f"  {section} unused config key(s): {', '.join(unused)}"
    print(  # ruff:ignore[print]  # terminal output
        f"{Fore.YELLOW if is_colored else ''}{msg}{Fore.RESET if is_colored else ''}"
    )


def _report(
    options: Parsed,
    runs: list[ToxEnvRunResult],
    *,
    journal_failed: bool,
    fail_fast: bool,
) -> int:
    def _print(color_: str, message: str) -> None:
        if options.verbosity:
            print(  # ruff:ignore[print]  # terminal output
                f"{color_ if options.is_colored else ''}{message}{Fore.RESET if options.is_colored else ''}"
            )

    successful, skipped = [], []
    for run in runs:
        successful.append(run.code == Outcome.OK or run.ignore_outcome or run.unavailable)
        skipped.append(run.skipped)
        duration_individual = [o.elapsed for o in run.outcomes] if options.verbosity >= DEFAULT_VERBOSITY else []
        extra = f"+cmd[{','.join(f'{i:.2f}' for i in duration_individual)}]" if duration_individual else ""
        setup = run.duration - sum(duration_individual)
        msg, color = _get_outcome_message(run)
        out = f"  {run.name}: {msg} ({run.duration:.2f}{f'=setup[{setup:.2f}]{extra}' if extra else ''} seconds)"
        _print(color, out)

    duration = time.monotonic() - options.start
    if not journal_failed and all(successful) and not all(skipped):
        _print(Fore.GREEN, f"  congratulations :) ({duration:.2f} seconds)")
        return Outcome.OK
    _print(Fore.RED, f"  evaluation failed :( ({duration:.2f} seconds)")
    if len(runs) == 1:
        return runs[0].code if not runs[0].skipped else 1
    if fail_fast:
        # under fail fast the run stops at the first failure, whose code is the documented overall exit code
        first_failed = next(
            (r for r in runs if not r.skipped and not r.ignore_outcome and not r.unavailable and r.code != Outcome.OK),
            None,
        )
        if first_failed is not None:
            return first_failed.code
    return 1


def _get_outcome_message(run: ToxEnvRunResult) -> tuple[str, str]:
    if run.unavailable:
        msg, color = "NOT AVAILABLE", Fore.YELLOW
    elif run.skipped:
        msg, color = "SKIP", Fore.YELLOW
    elif run.code == Outcome.OK:
        msg, color = "OK", Fore.GREEN
    elif run.ignore_outcome:
        msg, color = f"IGNORED FAIL code {run.code}", Fore.YELLOW
    else:
        msg, color = f"FAIL code {run.code}", Fore.RED
    return msg, color


__all__ = [
    "InstallPackageAction",
    "SkipMissingInterpreterAction",
    "env_run_create_flags",
    "execute",
    "run_order",
]
