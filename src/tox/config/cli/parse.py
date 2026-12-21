"""This module pulls together this package: create and parse CLI arguments for tox."""

from __future__ import annotations

__lazy_modules__ = [
    "contextlib",
    "locale",
    "pathlib",
    "tox.config.source",
    "tox.report",
    "tox.util.redact",
    f"{__spec__.parent}.parser",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

import locale
import os
from contextlib import redirect_stderr, suppress
from pathlib import Path
from typing import TYPE_CHECKING, Final, NamedTuple

from tox.config.source import Source, discover_source
from tox.report import HandledError, ToxHandler, setup_report
from tox.util.redact import redact_argv

from .parser import Parsed, ToxParser, forget_warnings

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from tox.session.state import State


def get_options(*args: str) -> Options:
    """Parse the command line arguments, the config file and the environment variables.

    :param args: the command line arguments

    :returns: the parsed options

    """
    completing: Final[bool] = "_ARGCOMPLETE" in os.environ
    skip_discovery = False
    if completing:
        args, skip_discovery = _completion_args()
    pos_args: tuple[str, ...] | None = None
    try:  # remove positional arguments passed to parser if specified, they are pulled directly from sys.argv
        pos_arg_at = args.index("--")
    except ValueError:
        pass
    else:
        pos_args = tuple(args[pos_arg_at + 1 :])
        args = args[:pos_arg_at]

    base = _get_base(args, completing=completing, skip_discovery=skip_discovery)
    parsed, cmd_handlers = _get_all(args, base, completing=completing)
    if base.guess_verbosity != parsed.verbosity:
        base.handler.update_verbosity(parsed.verbosity)
    return Options(parsed, pos_args, base.source, cmd_handlers, base.handler)


def _completion_args() -> tuple[tuple[str, ...], bool]:
    try:
        from argcomplete import lexers  # ruff:ignore[import-outside-top-level]  # avoids an import cycle
    except ImportError:
        raise SystemExit(0) from None
    from .completion import expand_completion_line  # ruff:ignore[import-outside-top-level]  # only for completion

    try:
        line = os.environ["COMP_LINE"]
        point = int(os.environ["COMP_POINT"])
        skip = int(os.environ["_ARGCOMPLETE"])
    except (KeyError, ValueError):
        raise SystemExit(0) from None
    if point < 0 or skip < 0:
        raise SystemExit(0)
    prefix = expand_completion_line(line[:point])
    full_line = expand_completion_line(line)
    if prefix is None or full_line is None:
        return (), True
    quote, current, _, _, _ = lexers.split_line(line, point)
    _, _, _, words, _ = lexers.split_line(prefix)
    typed = words[skip:]
    if "--" in typed:
        return tuple(typed), False
    if current.startswith("-") and not current.startswith("--"):
        typed.append(current[:2])
    last_option = typed[-1] if typed and typed[-1].startswith("-") else ""
    if _ends_before_discovery(current, last_option):
        return tuple(typed), True
    # The cursor word belongs to argcomplete. Only the surrounding words select the project.
    _, _, _, complete, _ = lexers.split_line(f"{full_line} ")
    cursor_in_word = bool(current or quote or (point < len(line) and not line[point].isspace()))
    remaining = complete[len(words) :]
    if cursor_in_word and remaining and remaining[0] != "--":
        option = remaining[0].partition("=")[0]
        if option.startswith("-c") or option in {"--conf", "--root"}:
            return (), True
        remaining = remaining[1:]
    return (*_selection_args(typed, current, last_option), *remaining), False


def _ends_before_discovery(completion_current: str | None, last_option: str) -> bool:
    if last_option in {"-c", "--conf", "--root", "-c=", "--conf=", "--root="}:
        return True
    if completion_current and "=" in completion_current and completion_current.startswith("-"):
        return True
    return bool(completion_current and not completion_current.startswith("-") and last_option and last_option != "-e")


def _selection_args(args: Sequence[str], completion_current: str | None, last_option: str) -> Sequence[str]:
    bare_option: Final[bool] = "=" not in last_option and (
        last_option.startswith("--") or len(last_option.removeprefix("-")) == 1
    )
    # The cursor word, if appended, has no attached value. Keep completed options that do.
    trailing_option: Final[bool] = bare_option or last_option == completion_current == "-"
    return args[:-1] if trailing_option else args


def _get_base(args: Sequence[str], *, completing: bool, skip_discovery: bool) -> _BaseOptions:
    parsed: Final[Parsed] = Parsed()
    with (
        suppress(SystemExit),
        Path(os.devnull).open("w", encoding=locale.getpreferredencoding(do_setlocale=False)) as file_handler,
        redirect_stderr(file_handler),
    ):
        ToxParser.base().parse_known_args(args, namespace=parsed)
    forget_warnings()  # building the guess parser warned into devnull, so the parsers below must warn again
    guess_verbosity: Final[int] = parsed.verbosity
    handler: Final[ToxHandler] = setup_report(guess_verbosity, parsed.is_colored)
    from tox.plugin.manager import MANAGER, Plugin  # ruff:ignore[import-outside-top-level]  # avoids an import cycle

    # Built-in and installed plugins can register option values before tox selects an inline plugin.
    preliminary: Final[Plugin] = Plugin()
    preliminary.load_plugins(None)
    pre_parser: Final[ToxParser] = ToxParser.core()
    preliminary.tox_add_option(pre_parser)
    pre_parser.fix_defaults()
    selected: Final[Parsed] = Parsed()
    if skip_discovery:
        MANAGER.load_plugins(None)
        return _BaseOptions(guess_verbosity, handler, _empty_source(None), None)
    try:
        with (
            Path(os.devnull).open("w", encoding=locale.getpreferredencoding(do_setlocale=False)) as file_handler,
            redirect_stderr(file_handler),
        ):
            to_parse: Final[list[str]] = [arg for arg in args if arg not in {"-h", "--help", "--version"}]
            unknown: Final[list[str]] = pre_parser.parse_known_args(to_parse, namespace=selected)[1]
            selectors: Final[tuple[str, str]] = ("config_file", "root_dir")
            selector_after_unknown: Final[bool] = _set_after_unknown(
                pre_parser, selected, to_parse, unknown, selectors
            ) is not None or _selector_in_unknown_cluster(pre_parser, selected, to_parse, unknown, selectors)
    except SystemExit:
        MANAGER.load_plugins(None)
        return _BaseOptions(guess_verbosity, handler, _empty_source(None), None)
    if selector_after_unknown:
        MANAGER.load_plugins(None)
        return _BaseOptions(guess_verbosity, handler, _empty_source(None), None)

    try:
        source = discover_source(selected.config_file, selected.root_dir)
    except HandledError:
        if not completing and not {"-h", "--help"}.intersection(args):
            raise
        source = _empty_source(selected.config_file)
        project_known = not completing
    else:
        project_known = True
    MANAGER.load_plugins(source.path if project_known else None)
    return _BaseOptions(guess_verbosity, handler, source, selected if project_known else None)


class _BaseOptions(NamedTuple):
    guess_verbosity: int
    handler: ToxHandler
    source: Source
    selected: Parsed | None


def _empty_source(config_file: Path | None) -> Source:
    from tox.config.source.tox_ini import ToxIni  # ruff:ignore[import-outside-top-level]  # avoids an import cycle

    # The placeholder path also selects the directory searched for toxfile.py.
    if config_file is None:
        return ToxIni(Path.cwd() / "tox.ini", content="")
    return ToxIni((config_file if config_file.is_dir() else config_file.parent) / "tox.ini", content="")


def _set_after_unknown(
    parser: ToxParser, parsed: Parsed, args: Sequence[str], unknown: Sequence[str], dests: Iterable[str]
) -> tuple[str, str] | None:
    # Compare parsed values, not spellings: an option can be abbreviated, joined with its value or sit in a cluster.
    first_unknown: Final[int | None] = next(
        (at for at, arg in enumerate(args) if _is_unknown_option(parser, parsed.command, arg, unknown)), None
    )
    if first_unknown is None:
        return None
    before = parser.parse_known_args(args[:first_unknown])[0]
    if before.command != parsed.command:  # the command follows the unknown option, and its parser sets the defaults
        before = parser.parse_known_args([parsed.command, *args[:first_unknown]])[0]
    return next(
        ((dest, args[first_unknown]) for dest in dests if getattr(parsed, dest, None) != getattr(before, dest, None)),
        None,
    )


def _is_unknown_option(parser: ToxParser, command: str, arg: str, unknown: Sequence[str]) -> bool:
    if not arg.startswith("-"):
        return False
    if arg in unknown:
        return True
    # Of a cluster of flags argparse reports only the unknown tail, -z for -rz.
    tails: Final[tuple[str, ...]] = tuple(
        tail[1:] for tail in unknown if len(tail) > 1 and tail[0] == "-" and tail[1] != "-"
    )
    if arg.startswith("--") or not arg.endswith(tails):
        return False
    return any(tail.startswith("-") for tail in parser.parse_known_args([command, arg])[1])


def _selector_in_unknown_cluster(
    parser: ToxParser, parsed: Parsed, args: Sequence[str], unknown: Sequence[str], dests: Iterable[str]
) -> bool:
    # If the inline plugin defines -l as a flag, -lc FILE selects FILE; if -l takes a value, it is cFILE. Read it as a
    # selector only when the value is the next word or looks like a path, so -zcommit still reaches a plugin's -z.
    for at, arg in enumerate(args):
        if arg.startswith("--") or not _is_unknown_option(parser, parsed.command, arg, unknown):
            continue
        # argparse stops a cluster at its first unknown letter and reports the rest, -Zc of -rZc. Only the text right
        # after that letter can continue the cluster if the letter is a plugin flag.
        tail = max(
            (word for word in unknown if word.startswith("-") and not word.startswith("--") and arg.endswith(word[1:])),
            key=len,
        )
        if not (rest := arg[len(arg) - len(tail) + 2 :]):
            continue
        with suppress(SystemExit):
            cluster = parser.parse_known_args([parsed.command, f"-{rest}", *args[at + 1 :]])[0]
            following = Path(args[at + 1]) if at + 1 < len(args) else None
            if any(
                (value := getattr(cluster, dest)) is not None
                and value != getattr(parsed, dest)
                and (value == following or _path_shaped(rest, value))
                for dest in dests
            ):
                return True
    return False


def _path_shaped(text: str, value: Path) -> bool:
    return "/" in text or os.sep in text or str(value) in {".", ".."} or text.endswith((".ini", ".toml", ".cfg"))


def _get_all(
    args: Sequence[str], base: _BaseOptions, *, completing: bool
) -> tuple[Parsed, dict[str, Callable[[State], int]]]:
    tox_parser = _get_parser()
    if completing:
        tox_parser.set_defaults(completion_project=(base.source, base.selected))
    try:
        import argcomplete  # ruff:ignore[import-outside-top-level]  # avoids an import cycle

        argcomplete.autocomplete(tox_parser)
    except ImportError:
        pass
    parsed, unknown = tox_parser.parse_known_args(args)
    parsed.remainder = unknown
    provision_options: Final[dict[str, str]] = {
        "no_provision": "--no-provision",
        "override": "-x/--override",
        "work_dir": "--workdir",
        "discover": "--discover",
        "skip_env_install": "--skip-env-install",
        "default_runner": "--runner",
    }
    # Only the plugin that tox has yet to provision knows whether its option takes what follows as a value.
    if (found := _set_after_unknown(tox_parser, parsed, args, unknown, provision_options)) is not None:
        dest, unknown_option = found
        tox_parser.error(
            f"argument {provision_options[dest]}: not allowed after the unrecognized argument "
            f"{redact_argv([unknown_option])[0]}, whose value it may be"
        )
    if getattr(parsed, "no_capture", False) and getattr(parsed, "result_json", None):
        tox_parser.error("argument -i/--no-capture: not allowed with argument --result-json")
    return parsed, {k: p for k, (_, p) in tox_parser.handlers.items()}


def _get_parser() -> ToxParser:
    tox_parser = ToxParser.core()  # load the core options
    # plus options setup by plugins
    from tox.plugin.manager import MANAGER  # ruff:ignore[import-outside-top-level]

    MANAGER.tox_add_option(tox_parser)
    tox_parser.fix_defaults()
    return tox_parser


class Options(NamedTuple):
    """The parsed command line options together with the state needed to run tox.

    :param parsed: the parsed command line options
    :param pos_args: the positional arguments passed after ``--``
    :param source: the source the configuration is read from
    :param cmd_handlers: the handlers of the sub-commands, keyed by command name
    :param log_handler: the handler that reports the log output

    """

    parsed: Parsed
    pos_args: Sequence[str] | None
    source: Source
    cmd_handlers: dict[str, Callable[[State], int]]
    log_handler: ToxHandler


def _get_parser_doc() -> ToxParser:
    # trigger register of tox env types (during normal run we call this later to handle plugins)
    from tox.plugin.manager import MANAGER  # ruff:ignore[import-outside-top-level]  # import cycle

    MANAGER.load_plugins(Path.cwd())

    parser = _get_parser()
    # Remove epilog message from help when formatting website docs
    parser.epilog = None
    return parser


__all__ = [
    "Options",
    "get_options",
]
