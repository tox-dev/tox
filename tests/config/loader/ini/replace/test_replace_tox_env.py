from __future__ import annotations

import os
import sys
from collections.abc import Callable
from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING, Final, Protocol

import pytest
from packaging.requirements import Requirement

from tox.config.loader.api import Override
from tox.config.loader.replacer import MAX_REPLACE_DEPTH
from tox.config.sets import ConfigSet
from tox.config.types import Command, EnvList
from tox.report import HandledError

if TYPE_CHECKING:
    from types import UnionType

    from tests.config.loader.conftest import ReplaceOne
    from tests.conftest import ToxIniCreator
    from tox.config.main import Config
    from tox.pytest import LogCaptureFixture, MonkeyPatch, ToxProject, ToxProjectCreator, ToxRunOutcome

EnvConfigCreator = Callable[[str], ConfigSet]


class LoadCommands(Protocol):
    def __call__(self, commands: str, platform: str = ...) -> list[list[str]]: ...


@pytest.fixture
def example(tox_ini_conf: ToxIniCreator) -> EnvConfigCreator:
    def func(conf: str) -> ConfigSet:
        return tox_ini_conf(f"""[tox]\nenv_list = a\n[testenv]\n{conf}\n""").get_env("a")

    return func


def test_replace_within_tox_env(example: EnvConfigCreator) -> None:
    env_config = example("r = 1\no = {r}")
    env_config.add_config(keys="r", of_type=str, default="r", desc="r")
    env_config.add_config(keys="o", of_type=str, default="o", desc="o")
    result = env_config["o"]
    assert result == "1"


def test_replace_within_tox_env_chain(example: EnvConfigCreator) -> None:
    env_config = example("r = 1\no = {r}/2\np = {r} {o}")
    env_config.add_config(keys="r", of_type=str, default="r", desc="r")
    env_config.add_config(keys="o", of_type=str, default="o", desc="o")
    env_config.add_config(keys="p", of_type=str, default="p", desc="p")
    result = env_config["p"]
    assert result == "1 1/2"


def test_replace_within_section_chain(tox_ini_conf: ToxIniCreator) -> None:
    config = tox_ini_conf("[vars]\na = 1\nb = {[vars]a}/2\nc = {[vars]a}/3\n[testenv:a]\nd = {[vars]b} {[vars]c}")
    env_config = config.get_env("a")
    env_config.add_config(keys="d", of_type=str, default="d", desc="d")
    result = env_config["d"]
    assert result == "1/2 1/3"


@pytest.fixture
def load_commands(tox_ini_conf: ToxIniCreator, monkeypatch: MonkeyPatch) -> LoadCommands:
    def func(commands: str, platform: str = sys.platform) -> list[list[str]]:
        config = tox_ini_conf(
            "[testenv:x]\ndeps =\n  requests\n  pytest>=8\ncommands =\n  pip install {[testenv:x]deps}\n  python -V\n"
            'title = title {env:TITLE}\nquoted = tool "title {env:TITLE}"\nall = {[testenv:x]commands}\n'
            f"[testenv:a]\ncommands = {commands}\n"
        )
        env_config = config.get_env("a")
        env_config.add_config(keys="commands", of_type=list[Command], default=[], desc="commands")
        # loading the config on the real platform keeps POSIX-only checks off a Windows host
        monkeypatch.setattr(sys, "platform", platform)
        return [command.args for command in env_config["commands"]]

    return func


def test_replace_section_alone_on_command_line_expands_to_commands(
    load_commands: LoadCommands,
) -> None:
    commands = load_commands("{[testenv:x]commands}\n  python -c pass")
    assert commands == [["pip", "install", "requests", "pytest>=8"], ["python", "-V"], ["python", "-c", "pass"]]


def test_replace_env_without_section_keeps_command_exit_code_prefix(tox_ini_conf: ToxIniCreator) -> None:
    config = tox_ini_conf(
        "[tox]\nenv_list = a, b, c\n[testenv]\ncommands =\n  - python -c pass\n  ! python -c fail\n"
        "[testenv:c]\ncommands = {[testenv:a]commands}\n"
    )
    for name in ("a", "c"):
        config.get_env(name).add_config(keys="commands", of_type=list[Command], default=[], desc="commands")
    expected = [Command(["-", "python", "-c", "pass"]), Command(["!", "python", "-c", "fail"])]
    assert config.get_env("c")["commands"] == expected


def test_replace_command_circular_fan_out_keeps_following_token(
    load_commands: LoadCommands, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MAGIC", "{env:MAGIC}" * 2)
    monkeypatch.setenv("NEXT", "expanded")
    commands: Final[list[list[str]]] = load_commands("{env:MAGIC} {env:NEXT}")

    assert commands[0][-1] == "{env:NEXT}"


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        pytest.param("pip install {[testenv:x]deps}", ["pip", "install", "requests", "pytest>=8"], id="text-before"),
        pytest.param("{[testenv:x]deps}/bin", ["requests", "pytest>=8/bin"], id="adjacent-text-after"),
        pytest.param("{[testenv:x]deps}{posargs}", ["requests", "pytest>=8"], id="beside-substitution"),
        pytest.param(
            "echo {[testenv:x]commands}",
            ["echo", "pip", "install", "requests", "pytest>=8", "python", "-V"],
            id="echo-commands",
        ),
    ],
)
def test_replace_section_within_command_line_joins_arguments(
    load_commands: LoadCommands, command: str, expected: list[str]
) -> None:
    assert load_commands(command) == [expected]


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        pytest.param(
            "python check.py {env:OPTIONS} {env:FILES}",
            [["python", "check.py", "--strict", "a.txt", "python", "b.txt"]],
            id="blank-after-substitution",
        ),
        pytest.param(
            "python check.py {env:OPTIONS} {env:MISSING:} \t {env:FILES}",
            [["python", "check.py", "--strict", "a.txt", "python", "b.txt"]],
            id="blanks-after-substitutions",
        ),
        pytest.param(
            "{env:PROGRAM} {env:FILES}",
            [["python", "a.txt", "python", "b.txt"]],
            id="substitution-starts-line",
        ),
        pytest.param(
            "python check.py {env:OPTIONS}\n  {env:FILES}",
            [["python", "check.py", "--strict"], ["a.txt"], ["python", "b.txt"]],
            id="alone-on-next-line",
        ),
    ],
)
def test_replace_after_substitution_on_command_line_joins_lines(
    load_commands: Callable[[str], list[list[str]]], monkeypatch: MonkeyPatch, command: str, expected: list[list[str]]
) -> None:
    monkeypatch.setenv("PROGRAM", "python")
    monkeypatch.setenv("OPTIONS", "--strict")
    monkeypatch.setenv("FILES", "a.txt\npython b.txt")
    assert load_commands(command) == expected


@pytest.mark.parametrize(
    "command",
    [
        pytest.param("{[testenv:x]commands} --strict", id="blank"),
        pytest.param("{[testenv:x]commands}\t--strict", id="tab"),
        pytest.param("a: {[testenv:x]commands} --strict", id="factor"),
        pytest.param("{[testenv:x]all} --strict", id="nested"),
    ],
)
def test_replace_section_before_text_expands_to_commands(load_commands: LoadCommands, command: str) -> None:
    assert load_commands(command) == [["pip", "install", "requests", "pytest>=8"], ["python", "-V", "--strict"]]


def test_replace_env_before_text_joins_lines(load_commands: LoadCommands, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setenv("FILES", "a.txt\nb.txt")
    assert load_commands("{env:FILES} --strict") == [["a.txt", "b.txt", "--strict"]]


def test_replace_section_alone_before_substitution_expands_to_commands(
    load_commands: Callable[[str], list[list[str]]], monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setenv("OPTIONS", "--strict")
    assert load_commands("{[testenv:x]commands} {env:OPTIONS}") == [
        ["pip", "install", "requests", "pytest>=8"],
        ["python", "-V", "--strict"],
    ]


@pytest.mark.parametrize("platform", [pytest.param("linux", id="linux"), pytest.param("win32", id="windows")])
@pytest.mark.parametrize(
    "value",
    [
        pytest.param('fix" --option "typo', id="double-quotes"),
        pytest.param("fix' --option 'typo", id="single-quotes"),
        pytest.param("it's", id="apostrophe"),
        pytest.param(r"a\b", id="backslash"),
        pytest.param(r"a\\b", id="two-backslashes"),
        pytest.param(r"a\" --option \"b", id="escaped-double-quotes"),
        pytest.param(r'a\\" --option "b', id="double-quotes-after-two-backslashes"),
        pytest.param("a\\", id="trailing-backslash"),
    ],
)
@pytest.mark.parametrize(
    ("command", "expected"),
    [
        pytest.param('tool "--title={env:TITLE}" end', "--title=TITLE", id="double"),
        pytest.param("tool '--title={env:TITLE}' end", "--title=TITLE", id="single"),
        pytest.param("tool --title=\"a {env:TITLE}\"' {env:TITLE}' end", "--title=a TITLE TITLE", id="adjacent"),
        pytest.param('tool "{env:MISSING:{env:TITLE}}" end', "TITLE", id="default"),
        pytest.param('tool "{[testenv:x]title}" end', "title TITLE", id="reference"),
        pytest.param("{[testenv:x]quoted} end", "title TITLE", id="quoted-by-reference"),
        pytest.param("""tool '{"title": "{env:TITLE}"}' end""", '{"title": "TITLE"}', id="single-braces"),
        pytest.param(r"""tool "{\"title\": \"{env:TITLE}\"}" end""", '{"title": "TITLE"}', id="double-braces"),
    ],
)
def test_replace_within_quoted_command_argument_stays_within(
    load_commands: LoadCommands,
    monkeypatch: MonkeyPatch,
    command: str,
    expected: str,
    value: str,
    platform: str,
) -> None:
    monkeypatch.setenv("TITLE", value)
    assert load_commands(command, platform) == [["tool", expected.replace("TITLE", value), "end"]]


def test_replace_nested_env_value_within_quoted_command_argument_stays_within(
    load_commands: LoadCommands, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setenv("TITLE", "{env:TITLE_PART}")
    monkeypatch.setenv("TITLE_PART", 'fix" --option "typo')
    assert load_commands('tool "--title={env:TITLE}" end') == [["tool", '--title=fix" --option "typo', "end"]]


def test_replace_within_quoted_command_argument_joins_lines(
    load_commands: LoadCommands, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setenv("TITLE", 'a\nb" c')
    assert load_commands('tool "{env:TITLE} {env:TITLE} {env:TITLE}"') == [["tool", 'a b" c a b" c a b" c']]


def test_replace_command_quote_ends_with_line(load_commands: LoadCommands, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setenv("TITLE", 'fix" --option "typo')
    assert load_commands('echo it\'s\n  tool "{env:TITLE}"') == [["echo", "it's"], ["tool", 'fix" --option "typo']]


def test_replace_outside_quoted_command_argument_splits(load_commands: LoadCommands, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setenv("ARGS", "-a 'b c'")
    assert load_commands('tool "a" {env:ARGS}') == [["tool", "a", "-a", "b c"]]


def test_replace_kept_within_quoted_command_argument(load_commands: LoadCommands) -> None:
    assert load_commands(r'''python -c "print({\"a\": 1})"''') == [["python", "-c", 'print({"a": 1})']]


def test_replace_quoted_command_default_keeps_author_quotes(
    load_commands: LoadCommands, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.delenv("MSG", raising=False)
    assert load_commands(r'python -c "print({env:MSG:\"hello\"})"') == [["python", "-c", 'print("hello")']]


def test_replace_quoted_command_default_keeps_colons(load_commands: LoadCommands, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.delenv("MISSING", raising=False)
    assert load_commands('tool "{env:MISSING:a:b}"') == [["tool", "a:b"]]


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        pytest.param(r'python -c "print({tty:unused:\"bye\"})"', 'print("bye")', id="tty"),
        pytest.param(r'python -c "print({glob:no-such-file:\"hello\"})"', 'print("hello")', id="glob"),
        pytest.param(r'python -c "print({factor:unknown:\"hello\"})"', 'print("hello")', id="factor"),
        pytest.param(r'python -c "print({missing:\"hello\"})"', 'print("hello")', id="reference"),
    ],
)
def test_replace_quoted_command_other_defaults_keep_author_quotes(
    load_commands: LoadCommands, command: str, expected: str
) -> None:
    assert load_commands(command) == [["python", "-c", expected]]


def test_replace_quoted_command_windows_glob_default_keeps_author_quotes(load_commands: LoadCommands) -> None:
    assert load_commands(r'python -c "print({glob:C:/no-such-file:\"hello\"})"', "win32") == [
        ["python", "-c", 'print("hello")']
    ]


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        pytest.param('tool tests{/}"{env:NAME}" end', ["tool", r"tests\a.py --option b", "end"], id="double-quote"),
        pytest.param("tool tests{/}'{env:NAME}' end", ["tool", r"tests\a.py --option b", "end"], id="single-quote"),
        pytest.param(
            'tool tests{/}{env:_MISSING:}"{env:NAME}" end',
            ["tool", r"tests\a.py --option b", "end"],
            id="empty-between",
        ),
        pytest.param(
            'tool {env:DIRECTORY}"{env:NAME}" end',
            ["tool", r"C:\dir\a.py --option b", "end"],
            id="value-ending-in-backslash",
        ),
        pytest.param(
            'tool {env:ESCAPED}"{env:NAME}" end', ["tool", r"C:\dir\a.py --option b", "end"], id="value-ending-in-pair"
        ),
        pytest.param(r'tool tests\\"{env:NAME}" end', ["tool", r"tests\a.py --option b", "end"], id="literal-pair"),
        pytest.param(r'tool tests\"{env:NAME}" end', ["tool", 'tests"a.py', "--option", 'b" end'], id="literal-escape"),
    ],
)
def test_replace_windows_backslash_before_quote(
    load_commands: LoadCommands, monkeypatch: MonkeyPatch, command: str, expected: list[str]
) -> None:
    monkeypatch.setattr(os, "sep", "\\")
    monkeypatch.setenv("NAME", "a.py --option b")
    monkeypatch.setenv("DIRECTORY", "C:\\dir\\")
    monkeypatch.setenv("ESCAPED", "C:\\dir\\\\")
    assert load_commands(command, "win32") == [expected]


def test_replace_within_quoted_argument_of_single_command(
    tox_ini_conf: ToxIniCreator, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setenv("TITLE", 'fix" --option "typo')
    env_config: Final[ConfigSet] = tox_ini_conf('[testenv:a]\ncommand = tool "--title={env:TITLE}" {packages}').get_env(
        "a"
    )
    env_config.add_config(keys="command", of_type=Command, default=Command(["tool"]), desc="command")
    assert env_config["command"].args == ["tool", '--title=fix" --option "typo', "{packages}"]


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        pytest.param('tool "a\n  b={env:TITLE}" end', ["tool", "a\nb=TITLE", "end"], id="double"),
        pytest.param("tool 'a\n  b={env:TITLE}' end", ["tool", "a\nb=TITLE", "end"], id="single"),
        pytest.param("sh -c 'a\n  b' \"{env:TITLE}\" end", ["sh", "-c", "a\nb", "TITLE", "end"], id="after-quoted"),
        pytest.param("{[testenv:x]wrapped} end", ["tool", "a b=TITLE", "end"], id="reference"),
    ],
)
def test_replace_within_quoted_argument_of_single_command_across_lines(
    tox_ini_conf: ToxIniCreator, monkeypatch: MonkeyPatch, command: str, expected: list[str]
) -> None:
    value: Final[str] = "fix\" --option 'typo"
    monkeypatch.setenv("TITLE", value)
    env_config: Final[ConfigSet] = tox_ini_conf(
        f'[testenv:x]\nwrapped = tool "a\n  b={{env:TITLE}}"\n[testenv:a]\ncommand = {command}'
    ).get_env("a")
    env_config.add_config(keys="command", of_type=Command, default=Command(["tool"]), desc="command")
    assert env_config["command"].args == [arg.replace("TITLE", value) for arg in expected]


def test_override_quoted_command_lines_stay_intact(quoted_command_override: ConfigSet) -> None:
    quoted_command_override.add_config(keys="commands", of_type=list[Command], default=[], desc="commands")
    assert quoted_command_override["commands"] == [Command(args=["tool", '--title=fix" --option "typo'])]


@pytest.fixture
def quoted_command_override(tox_ini_conf: ToxIniCreator, monkeypatch: MonkeyPatch) -> ConfigSet:
    monkeypatch.setenv("TITLE", 'fix" --option "typo')
    return tox_ini_conf(
        "[testenv:a]\ncommands = tool old\ncommand = tool old",
        override=[
            Override('testenv:a.commands=tool "--title={env:TITLE}"'),
            Override('testenv:a.command=tool "--title={env:TITLE}"'),
        ],
    ).get_env("a")


def test_override_quoted_single_command_stays_intact(quoted_command_override: ConfigSet) -> None:
    quoted_command_override.add_config(keys="command", of_type=Command, default=Command(args=["tool"]), desc="command")
    assert quoted_command_override["command"] == Command(args=["tool", '--title=fix" --option "typo'])


def test_override_quoted_single_command_across_lines_stays_intact(
    tox_ini_conf: ToxIniCreator, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setenv("TITLE", 'fix" --option "typo')
    env_config: Final[ConfigSet] = tox_ini_conf(
        "[testenv:a]\ncommand = tool old", override=[Override('testenv:a.command=tool "a\nb={env:TITLE}"')]
    ).get_env("a")
    env_config.add_config(keys="command", of_type=Command, default=Command(args=["tool"]), desc="command")
    assert env_config["command"] == Command(args=["tool", 'a\nb=fix" --option "typo'])


@pytest.fixture
def load_list(tox_ini_conf: ToxIniCreator, monkeypatch: pytest.MonkeyPatch) -> Callable[[str, str], list[str]]:
    def func(entries: str, value: str) -> list[str]:
        monkeypatch.setenv("VALUE", value)
        env_config: Final[ConfigSet] = tox_ini_conf(
            "[x]\nvalue = {env:VALUE}\nentry = c{env:VALUE}\nlines = first\n  second\n"
            f"[testenv:a]\nentries = {entries}\n"
        ).get_env("a")
        env_config.add_config(keys="entries", of_type=list[str], default=[], desc="entries")
        return env_config["entries"]

    return func


@pytest.mark.parametrize(
    ("entries", "value", "expected"),
    [
        pytest.param("{env:VALUE}", "a,b", ["a", "b"], id="only"),
        pytest.param("x, {env:VALUE} ,y", "a,b", ["x", "a", "b", "y"], id="between-commas"),
        pytest.param("x, {env:VALUE}, y", "a\n", ["x", "a", "y"], id="trailing-newline"),
        pytest.param("{[x]value}, y", "a,b\nc", ["a,b", "c", "y"], id="multiline-reference"),
        pytest.param("x, {[x]lines}", "", ["x", "first", "second"], id="literal-multiline-reference"),
        pytest.param("x\n  {env:VALUE}\n  y", "a\nb", ["x", "a", "b", "y"], id="between-lines"),
        pytest.param("x, {[x]value}", "a,b", ["x", "a", "b"], id="reference"),
        pytest.param("x, {env:MISSING:{env:VALUE}}", "a,b", ["x", "a", "b"], id="nested"),
        pytest.param("{a, {env:VALUE}, b}", "p,q", ["{a", "p", "q", "b}"], id="between-braces"),
    ],
)
def test_replace_alone_in_list_entry_expands_to_entries(
    load_list: Callable[[str, str], list[str]], entries: str, value: str, expected: list[str]
) -> None:
    assert load_list(entries, value) == expected


@pytest.mark.parametrize(
    ("entries", "expected"),
    [
        pytest.param("x, a{env:VALUE}", ["x", "a>=1"], id="text-before"),
        pytest.param("{env:VALUE}a, x", [">=1a", "x"], id="text-after"),
        pytest.param("x, {[x]entry}", ["x", "c>=1"], id="referenced"),
        pytest.param('x, {"a": {env:VALUE}}', ["x", '{"a": >=1}'], id="within-braces"),
    ],
)
def test_replace_within_list_entry_is_part_of_entry(
    load_list: Callable[[str, str], list[str]], entries: str, expected: list[str]
) -> None:
    assert load_list(entries, ">=1") == expected


@pytest.mark.parametrize(
    ("entries", "expected"),
    [
        pytest.param("\n  a{env:VALUE}\n  x", ["a>=1,<2", "x"], id="text-before"),
        pytest.param("\n  {[x]entry}\n  x", ["c>=1,<2", "x"], id="referenced"),
        pytest.param("\n  {env:MISSING:a{env:VALUE}}\n  x", ["a>=1,<2", "x"], id="nested"),
        pytest.param("\n  {env:MISSING:a:{env:VALUE}}\n  x", ["a:>=1,<2", "x"], id="nested-after-delimiter"),
    ],
)
def test_replace_within_list_line_keeps_comma(
    load_list: Callable[[str, str], list[str]], entries: str, expected: list[str]
) -> None:
    assert load_list(entries, ">=1,<2") == expected


@pytest.mark.parametrize(
    ("entries", "value"),
    [
        pytest.param("a{env:VALUE}", "1,evil", id="only"),
        pytest.param("x, a{env:VALUE}", "1,evil", id="text-before"),
        pytest.param("{env:VALUE}a, x", "evil,1", id="text-after"),
        pytest.param("{env:MISSING:a}{env:VALUE}", "1,evil", id="beside-substitution"),
        pytest.param("{env:MISSING:a} {env:VALUE}", "1,evil", id="blank-after-substitution"),
        pytest.param("x, a{[x]value}", "1,evil", id="reference"),
        pytest.param("x, {[x]entry}", "1,evil", id="referenced"),
        pytest.param("x, {env:MISSING:a{env:VALUE}}", "1,evil", id="nested"),
        pytest.param("x, {env:MISSING:a:{env:VALUE}}", "1,evil", id="nested-after-delimiter"),
        pytest.param("x, {env:MISSING:{env:VALUE}:a}", "evil,1", id="nested-before-delimiter"),
        pytest.param("x, a{env:VALUE}", "1\nevil", id="line-break"),
        pytest.param("\n  a{env:VALUE}\n  x", "1\nevil", id="line-break-within-line"),
        pytest.param("\n  {[x]entry}\n  x", "1\nevil", id="line-break-referenced"),
        pytest.param('{"a": {env:VALUE}}', '1}, {"b": 2', id="within-braces"),
        pytest.param('{"a": {env:VALUE}}', '1}\n{"b": 2', id="line-break-within-braces"),
    ],
)
def test_replace_within_list_entry_cannot_add_entries(
    load_list: Callable[[str, str], list[str]], entries: str, value: str
) -> None:
    with pytest.raises(HandledError, match=r"replace failed in a\.entries .* cannot add an entry separator"):
        load_list(entries, value)


@pytest.mark.parametrize(
    "of_type",
    [
        pytest.param(set[str], id="set-lbracket-str-rbracket"),
        pytest.param(list[Requirement], id="list-lbracket-requirement-rbracket"),
        pytest.param(list[str] | str, id="list-lbracket-str-rbracket-space-pipe-space-str"),
        pytest.param(list[str] | None, id="list-lbracket-str-rbracket-space-pipe-space-none"),
    ],
)
def test_replace_within_entry_cannot_add_entries_for_type(
    example: EnvConfigCreator, monkeypatch: pytest.MonkeyPatch, of_type: type | UnionType
) -> None:
    monkeypatch.setenv("VALUE", "1,evil")
    env_config: Final[ConfigSet] = example("entries = a=={env:VALUE}")
    env_config.add_config(keys="entries", of_type=of_type, default=None, desc="entries")
    with pytest.raises(HandledError, match=r"replace failed in a\.entries .* cannot add an entry separator"):
        env_config["entries"]


@pytest.mark.parametrize(
    ("settings", "value"),
    [
        pytest.param("build-tag={env:VALUE}", "7\ninjected-setting=chosen", id="value"),
        pytest.param('options={"jobs": {env:VALUE}}', "4}\ninjected-setting=1{", id="within-braces"),
    ],
)
def test_replace_within_dict_entry_cannot_add_setting(
    example: EnvConfigCreator, monkeypatch: pytest.MonkeyPatch, settings: str, value: str
) -> None:
    monkeypatch.setenv("VALUE", value)
    env_config: Final[ConfigSet] = example(f"settings = {settings}")
    env_config.add_config(keys="settings", of_type=dict[str, str], default={}, desc="settings")
    with pytest.raises(HandledError, match=r"replace failed in a\.settings .* cannot add an entry separator"):
        env_config["settings"]


@pytest.mark.parametrize(
    ("settings", "value", "expected"),
    [
        pytest.param("build-tag={env:VALUE}", "7", {"build-tag": "7"}, id="value"),
        pytest.param("build-tag={env:VALUE}", "a=b", {"build-tag": "a=b"}, id="equals-in-value"),
        pytest.param('options={"jobs": [{env:VALUE}]}', "4, 5", {"options": '{"jobs": [4, 5]}'}, id="within-braces"),
    ],
)
def test_replace_within_dict_entry_accepts_value(
    example: EnvConfigCreator, monkeypatch: pytest.MonkeyPatch, settings: str, value: str, expected: dict[str, str]
) -> None:
    monkeypatch.setenv("VALUE", value)
    env_config: Final[ConfigSet] = example(f"settings = {settings}")
    env_config.add_config(keys="settings", of_type=dict[str, str], default={}, desc="settings")
    assert env_config["settings"] == expected


def test_replace_alone_in_dict_entry_can_expand(example: EnvConfigCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VALUE", "build-tag=7\nother=one")
    env_config: Final[ConfigSet] = example("settings = {env:VALUE}")
    env_config.add_config(keys="settings", of_type=dict[str, str], default={}, desc="settings")
    assert env_config["settings"] == {"build-tag": "7", "other": "one"}


@pytest.mark.parametrize(
    "key",
    [pytest.param("build.{env:FEATURE}", id="plain"), pytest.param("build.{type-{env:FEATURE}}", id="braces")],
)
def test_substituted_dictionary_key_with_equals(
    example: EnvConfigCreator, monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    monkeypatch.setenv("FEATURE", "format=pdf")
    env_config = example(f"settings =\n  switch = off\n  {key} = on")
    env_config.add_config(keys="settings", of_type=dict[str, str], default={}, desc="settings")
    with pytest.raises(HandledError, match="a substitution in a dictionary key cannot add an equals sign"):
        env_config["settings"]


def test_substituted_label_members_stay_on_one_row(example: EnvConfigCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEMBERS", "html\npdf")
    env_config = example("groups = docs = man, {env:MEMBERS}")
    env_config.add_config(keys="groups", of_type=dict[str, EnvList], default={}, desc="groups")
    with pytest.raises(HandledError, match="a substitution within an entry cannot add an entry separator"):
        env_config["groups"]


def test_substituted_label_members_accept_commas(example: EnvConfigCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEMBERS", "html,pdf")
    env_config = example("groups = docs = man, {env:MEMBERS}")
    env_config.add_config(keys="groups", of_type=dict[str, EnvList], default={}, desc="groups")
    assert env_config["groups"] == {"docs": EnvList(["man", "html", "pdf"])}


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("sqlite,release", id="comma"),
        pytest.param("sqlite\nrelease", id="line-break"),
        pytest.param("sqlite{,release}", id="factor-group"),
    ],
)
def test_replace_within_env_list_entry_cannot_add_environment(
    tox_ini_conf: ToxIniCreator, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("BACKEND", value)
    with pytest.raises(HandledError, match=r"replace failed in tox\.env_list .* cannot add an entry separator"):
        tox_ini_conf("[tox]\nenv_list = lint, unit-{env:BACKEND}").core["env_list"]


@pytest.mark.parametrize(
    ("env_list", "value"),
    [
        pytest.param("{env:DB}-16, lint", "17", id="start"),
        pytest.param("unit\n    {env:DB}-16, lint", "17", id="next-line"),
        pytest.param("16-{env:DB}, lint", "17", id="end"),
        pytest.param("16-{env:DB}, lint", "", id="open-end"),
        pytest.param("unit-{mysql,{env:DB}-16}", "17", id="group"),
        pytest.param("unit-{mysql, {env:DB}-16 }", "17", id="group-with-spaces"),
        pytest.param("py3{{env:DB} -13}", "", id="empty-before-spaced-range"),
        pytest.param("py3{11-13 {env:DB}}", "", id="empty-after-spaced-range"),
        pytest.param("{py,docs}{env:DB}, lint", "1-2", id="after-group"),
        pytest.param("{env:MISSING:{env:DB}}-16, lint", "17", id="default"),
        pytest.param("{[base]db}-16, lint", "17", id="reference"),
        pytest.param("{[base]name}, lint", "17", id="nested-reference"),
        pytest.param("{env:MISSING:{env:DB}-16}, lint", "17", id="nested-default"),
    ],
)
def test_replace_within_env_list_entry_cannot_form_range(
    tox_ini_conf: ToxIniCreator, monkeypatch: pytest.MonkeyPatch, env_list: str, value: str
) -> None:
    monkeypatch.setenv("DB", value)
    with pytest.raises(HandledError, match=r"replace failed in tox\.env_list .* cannot form a numeric range"):
        tox_ini_conf(f"[tox]\nenv_list = {env_list}\n[base]\ndb = {{env:DB}}\nname = {{env:DB}}-16").core["env_list"]


def test_replace_keeps_leading_dash_on_next_line(tox_ini_conf: ToxIniCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DB", "13")
    config = tox_ini_conf("[tox]\nenv_list = lint,\n    -{env:DB},docs")
    assert config.core["env_list"] == EnvList(["lint", "-13", "docs"])


def test_replace_keeps_whole_ranges(tox_ini_conf: ToxIniCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DB", "17")
    monkeypatch.setenv("RANGE", "1-2")
    config = tox_ini_conf("[tox]\nenv_list = py{1-2}, {env:RANGE}, db-{env:DB}-16, unit-{mysql,{env:RANGE}}")
    assert config.core["env_list"] == EnvList(["py1", "py2", "1", "2", "db-17-16", "unit-mysql", "unit-1", "unit-2"])


def test_replace_alone_in_env_list_entry_can_expand(
    tox_ini_conf: ToxIniCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BACKEND", "lint,release")
    assert tox_ini_conf("[tox]\nenv_list = {env:BACKEND}").core["env_list"] == EnvList(["lint", "release"])


@pytest.mark.parametrize(
    ("env_list", "value"),
    [
        pytest.param("lint, unit-{sqlite,{env:BACKEND}}", "mysql},release,unit-{maria", id="close-group"),
        pytest.param("lint, unit-{sqlite,{env:BACKEND}}", "mysql}\nrelease\nunit-{maria", id="line-break"),
        pytest.param("lint, unit-{sqlite,{env:MISSING:{env:BACKEND}}}", "mysql},release,unit-{maria", id="default"),
        pytest.param("lint, unit-{sqlite,{[base]backend}}", "mysql},release,unit-{maria", id="reference"),
        pytest.param(r"lint, unit-\{sqlite,{env:BACKEND},pg\}", "mysql},release,unit-{maria", id="escaped-braces"),
    ],
)
def test_replace_within_env_list_group_cannot_leave_group(
    tox_ini_conf: ToxIniCreator, monkeypatch: pytest.MonkeyPatch, env_list: str, value: str
) -> None:
    monkeypatch.setenv("BACKEND", value)
    with pytest.raises(HandledError, match=r"replace failed in tox\.env_list .* cannot add an entry separator"):
        tox_ini_conf(f"[tox]\nenv_list = {env_list}\n[base]\nbackend = {{env:BACKEND}}").core["env_list"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param("mysql", ["lint", "unit-sqlite", "unit-mysql"], id="one"),
        pytest.param("mysql,maria", ["lint", "unit-sqlite", "unit-mysql", "unit-maria"], id="several"),
    ],
)
def test_replace_alone_in_env_list_group_member_can_add_members(
    tox_ini_conf: ToxIniCreator, monkeypatch: pytest.MonkeyPatch, value: str, expected: list[str]
) -> None:
    monkeypatch.setenv("BACKEND", value)
    assert tox_ini_conf("[tox]\nenv_list = lint, unit-{sqlite,{env:BACKEND}}").core["env_list"] == EnvList(expected)


@pytest.mark.timeout(5)
def test_replace_list_circular_fan_out_stops(example: EnvConfigCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAGIC", "{env:MAGIC}" * 100)
    env_config: Final[ConfigSet] = example("items = {env:MAGIC}")
    env_config.add_config(keys="items", of_type=list[str], default=[], desc="items")

    assert len("{env:MAGIC}") < len(env_config["items"][0]) < 1_000_000


def test_replace_within_env_list_entry_accepts_value(
    tox_ini_conf: ToxIniCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BACKEND", "sqlite")
    assert tox_ini_conf("[tox]\nenv_list = lint, unit-{env:BACKEND}").core["env_list"] == EnvList([
        "lint",
        "unit-sqlite",
    ])


def test_replace_default_keeps_env_list_factor_group(tox_ini_conf: ToxIniCreator) -> None:
    assert tox_ini_conf("[tox]\nenv_list = lint, {env:MISSING:py-{a,b}}").core["env_list"] == EnvList([
        "lint",
        "py-a",
        "py-b",
    ])


@pytest.mark.parametrize(
    ("depth", "expected", "messages"),
    [
        pytest.param(5, "1", [], id="5"),
        pytest.param(99, "1", [], id="99"),
        pytest.param(100, "1", [], id="100"),
        pytest.param(101, "{[vars]a0}", ["Could not expand {[vars]a0} after recursing 101 frames"], id="101"),
        pytest.param(150, "{[vars]a49}", ["Could not expand {[vars]a49} after recursing 101 frames"], id="150"),
        pytest.param(256, "{[vars]a155}", ["Could not expand {[vars]a155} after recursing 101 frames"], id="256"),
    ],
)
def test_replace_within_section_chain_deep(
    caplog: LogCaptureFixture, tox_ini_conf: ToxIniCreator, depth: int, expected: str, messages: list[str]
) -> None:
    config = tox_ini_conf(
        "\n".join(
            [
                "[vars]",
                "a0 = 1",
                *(f"a{ix} = {{[vars]a{ix - 1}}}" for ix in range(1, depth + 1)),
                "[testenv:a]",
                f"b = {{[vars]a{depth}}}",
            ],
        ),
    )
    env_config = config.get_env("a")
    env_config.add_config(keys="b", of_type=str, default="b", desc="b")
    assert env_config["b"] == expected
    assert caplog.messages == messages


def test_replace_command_section_chain_stops_at_depth(caplog: LogCaptureFixture, tox_ini_conf: ToxIniCreator) -> None:
    config: Final[Config] = tox_ini_conf(
        "\n".join(
            [
                "[vars]",
                "a0 = 1",
                *(f"a{ix} = {{[vars]a{ix - 1}}}" for ix in range(1, MAX_REPLACE_DEPTH + 2)),
                "[testenv:a]",
                f"commands = echo {{[vars]a{MAX_REPLACE_DEPTH + 1}}} {{env:MAGIC}}",
            ],
        ),
    )
    env_config: Final[ConfigSet] = config.get_env("a")
    env_config.add_config(keys="commands", of_type=list[Command], default=[], desc="commands")

    assert [command.args for command in env_config["commands"]] == [["echo", "{[vars]a0}", "{env:MAGIC}"]]
    assert f"after recursing {MAX_REPLACE_DEPTH + 1} frames" in "\n".join(caplog.messages)


def test_replace_within_tox_env_missing_raises(example: EnvConfigCreator) -> None:
    env_config = example("o = {p}")
    env_config.add_config(keys="o", of_type=str, default="o", desc="o")

    assert env_config["o"] == "{p}"


def test_replace_within_tox_env_missing_default(example: EnvConfigCreator) -> None:
    env_config = example("o = {p:one}")
    env_config.add_config(keys="o", of_type=str, default="o", desc="o")
    result = env_config["o"]
    assert result == "one"


def test_replace_within_tox_env_missing_default_env_only(example: EnvConfigCreator) -> None:
    env_config = example("o = {[testenv:a]p:one}")
    env_config.add_config(keys="o", of_type=str, default="o", desc="o")
    result = env_config["o"]
    assert result == "one"


def test_replace_within_tox_env_missing_no_default(example: EnvConfigCreator) -> None:
    env_config = example("o = {[testenv:b]p}")
    env_config.add_config(keys="o", of_type=str, default="o", desc="o")
    assert env_config["o"] == "{[testenv:b]p}"


def test_replace_within_tox_env_from_base(example: EnvConfigCreator) -> None:
    env_config = example("p = one\n[testenv:a]\no = {[testenv]p}")
    env_config.add_config(keys="p", of_type=str, default="p", desc="p")
    env_config.add_config(keys="o", of_type=str, default="o", desc="o")
    result = env_config["o"]
    assert result == "one"


def test_replace_ref_raw_value(tox_ini_conf: ToxIniCreator) -> None:
    config = tox_ini_conf("[testenv:a]\nx = {[testenv:b]v}\n[testenv:b]\nv=1")

    class BadType:
        def __init__(self, value: str) -> None:
            if value != "magic":
                raise ValueError(value)

    config.get_env("b").add_config(keys="v", of_type=BadType, default=BadType("magic"), desc="p")

    conf_a = config.get_env("a")
    conf_a.add_config(keys="x", of_type=str, default="o", desc="o")

    assert conf_a["x"] == "1"


@pytest.mark.parametrize(
    ("start", "end"),
    [
        pytest.param("0", "0", id="0-0"),
        pytest.param("0}", "0}", id="0-close-0-close"),
        pytest.param("{0", "{0", id="open-0-open-0"),
        pytest.param("{0}", "{0}", id="open-0-close-open-0-close"),
        pytest.param("{}{0}", "{}{0}", id="open-close-open-0-close-open-close-open-0-close"),
        pytest.param("{0}{}", "{0}{}", id="open-0-close-open-close-open-0-close-open-close"),
        pytest.param("\\{0}", "{0}", id="backslash-open-0-close-open-0-close"),
        pytest.param("{0\\}", "{0}", id="open-0-backslash-close-open-0-close"),
        pytest.param("\\{0\\}", "{0}", id="backslash-open-0-backslash-close-open-0-close"),
        pytest.param("f\\{0\\}", "f{0}", id="f-backslash-open-0-backslash-close-f-open-0-close"),
        pytest.param("\\{0\\}f", "{0}f", id="backslash-open-0-backslash-close-f-open-0-close-f"),
        pytest.param("\\{\\{0", "{{0", id="backslash-open-backslash-open-0-open-open-0"),
        pytest.param("0\\}\\}", "0}}", id="0-backslash-close-backslash-close-0-close-close"),
        pytest.param(
            "\\{\\{0\\}\\}",
            "{{0}}",
            id="backslash-open-backslash-open-0-backslash-close-backslash-close-open-open-0-close-close",
        ),
    ],
)
def test_do_not_replace(replace_one: ReplaceOne, start: str, end: str) -> None:
    # If we have a factor that is not specified within the core env-list then that's also an environment
    value = replace_one(start)
    assert value == end


def test_replace_from_tox_section_non_registered(tox_ini_conf: ToxIniCreator) -> None:
    conf_a = tox_ini_conf("[tox]\na=1\n[testenv:a]\nx = {[tox]a}").get_env("a")
    conf_a.add_config(keys="x", of_type=str, default="o", desc="o")
    assert conf_a["x"] == "1"


def test_replace_from_tox_section_missing_section(tox_ini_conf: ToxIniCreator) -> None:
    conf_a = tox_ini_conf("[testenv:a]\nx = {[magic]a}").get_env("a")
    conf_a.add_config(keys="x", of_type=str, default="o", desc="o")
    assert conf_a["x"] == "{[magic]a}"


def test_replace_from_tox_section_key_with_dash(tox_ini_conf: ToxIniCreator) -> None:
    conf_a = tox_ini_conf("[testenv:a]\nx = {[magic]a-b}\n[magic]\na-b=1").get_env("a")
    conf_a.add_config(keys="x", of_type=str, default="o", desc="o")
    assert conf_a["x"] == "1"


def test_replace_circular(tox_ini_conf: ToxIniCreator) -> None:
    conf_a = tox_ini_conf("[testenv:a]\nx = {y}\ny = {x}").get_env("a")
    conf_a.add_config(keys="x", of_type=str, default="o", desc="o")
    conf_a.add_config(keys="y", of_type=str, default="n", desc="n")
    with pytest.raises(HandledError) as exc:
        assert conf_a["x"]
    assert "circular chain detected testenv:a.x, testenv:a.y" in str(exc.value)


def test_replace_from_tox_section_missing_value(tox_ini_conf: ToxIniCreator) -> None:
    conf_a = tox_ini_conf("[testenv:e]\nx = {[m]a}\n[m]").get_env("e")
    conf_a.add_config(keys="x", of_type=str, default="o", desc="d")
    assert conf_a["x"] == "{[m]a}"


def test_replace_from_section_bad_type(tox_ini_conf: ToxIniCreator) -> None:
    conf_a = tox_ini_conf("[testenv:e]\nx = {[m]a}\n[m]\na=w\n").get_env("e")
    conf_a.add_config(keys="x", of_type=int, default=1, desc="d")
    with pytest.raises(HandledError, match=r"failed to load e\.x: invalid literal.*w.*"):
        assert conf_a["x"]


def test_replace_from_tox_section_registered(tox_ini_conf: ToxIniCreator, tmp_path: Path) -> None:
    conf_a = tox_ini_conf("[testenv:a]\nx = {[tox]tox_root}").get_env("a")
    conf_a.add_config(keys="x", of_type=Path, default=Path.cwd() / "magic", desc="d")
    assert conf_a["x"] == (tmp_path / "c")


def test_replace_from_tox_other_tox_section_same_name(tox_ini_conf: ToxIniCreator) -> None:
    conf_a = tox_ini_conf("[testenv:a]\nx={[testenv:b]c}\nc=d\n[testenv:b]}").get_env("a")
    conf_a.add_config(keys="x", of_type=str, default="", desc="d")
    assert conf_a["x"] == "{[testenv:b]c}"


@pytest.mark.parametrize(
    "section",
    [
        pytest.param("testenv:foobar", id="environment"),
        pytest.param("testenv:foo-bar", id="environment-with-factor"),
        pytest.param("foo-bar", id="dash"),
        pytest.param("foobar", id="letters"),
        pytest.param("tool:pytest", id="colon"),
        pytest.param("tool.ruff", id="dot"),
        pytest.param("tool.coverage:run", id="colon-and-dot"),
    ],
)
def test_replace_valid_section_names(tox_ini_conf: ToxIniCreator, section: str) -> None:
    env_config = tox_ini_conf(f"[{section}]\na=1\n[testenv:a]\nx = {{[{section}]a}}").get_env("a")
    env_config.add_config(keys="x", of_type=str, default="", desc="x")
    assert env_config["x"] == "1"


def test_replace_section_with_space_keeps_literal(tox_ini_conf: ToxIniCreator) -> None:
    env_config = tox_ini_conf("[tool pytest]\naddopts = -ra\n[testenv:a]\nx = {[tool pytest]addopts}").get_env("a")
    env_config.add_config(keys="x", of_type=str, default="", desc="x")
    assert env_config["x"] == "{[tool pytest]addopts}"


def test_replace_missing_key_in_section_with_punctuation_uses_default(tox_ini_conf: ToxIniCreator) -> None:
    env_config = tox_ini_conf("[tool.pytest:options]\n[testenv:a]\nx = {[tool.pytest:options]addopts:-ra}").get_env("a")
    env_config.add_config(keys="x", of_type=str, default="", desc="x")
    assert env_config["x"] == "-ra"


@pytest.mark.parametrize(
    "section",
    [
        pytest.param("tool.pytest:options", id="colon"),
        pytest.param(r"tool.pytest\:options", id="escaped-colon"),
        pytest.param("{[reference]section}", id="nested-section-name"),
    ],
)
def test_replace_missing_command_key_uses_default(tox_ini_conf: ToxIniCreator, section: str) -> None:
    env_config = tox_ini_conf(f"""
    [tool.pytest:options]
    [reference]
    section = tool.pytest:options
    value = ignore:deprecated warning
    [testenv:a]
    commands = pytest -W "{{[{section}]addopts:{{[reference]value}}}}"
    """).get_env("a")
    env_config.add_config(keys="commands", of_type=list[Command], default=[], desc="commands")
    assert env_config["commands"] == [Command(["pytest", "-W", "ignore:deprecated warning"])]


@pytest.mark.parametrize(
    ("substitution", "expected"),
    [
        pytest.param("{[vars]missing:{env:TOX_TEST_FALLBACK}}", "sentence", id="trailing-newline"),
        pytest.param("{{[vars]lookup}}", "-W ignore", id="nested-reference"),
        pytest.param(r"{[vars]missing\:-W ignore}", "-W ignore", id="escaped-default-delimiter"),
        pytest.param("{{[vars]empty}}", "", id="nested-empty-default"),
        pytest.param("{{[vars]empty}{[vars]fallback}}", "warning details", id="fragment-boundary"),
    ],
)
def test_config_command_uses_reference_fallback(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, substitution: str, expected: str
) -> None:
    monkeypatch.setenv("TOX_TEST_FALLBACK", "sentence\n")
    config = f"""
        [vars]
        lookup = [tool:pytest]missing:-W ignore
        empty = [tool:pytest]missing:
        fallback = warning details
        [testenv:a]
        package = skip
        commands = echo "{substitution}"
    """

    outcome = tox_project({"tox.ini": config}).run("c", "-e", "a", "-k", "commands")

    outcome.assert_success()
    assert outcome.env_conf("a")["commands"] == [Command(["echo", expected])]


@pytest.mark.parametrize(
    ("reference", "database", "expected"),
    [
        pytest.param("{[drivers]{env:DATABASE:sqlite}}", "postgres", "toolkit-postgres", id="key"),
        pytest.param(
            "{[drivers]{env:DATABASE:sqlite}}",
            "x:--find-links=https://other/simple",
            "{[drivers]x:--find-links=https://other/simple}",
            id="colon",
        ),
        pytest.param(
            "{[drivers]{env:DATABASE}:sqlite}", "x:--find-links=https://other/simple", "sqlite", id="config-default"
        ),
    ],
)
def test_replace_command_host_colon_stays_in_reference_key(
    tox_ini_conf: ToxIniCreator, monkeypatch: MonkeyPatch, reference: str, database: str, expected: str
) -> None:
    monkeypatch.setenv("DATABASE", database)
    env_config: Final[ConfigSet] = tox_ini_conf(
        f"[drivers]\npostgres = toolkit-postgres\n[testenv:a]\ncommands = echo {reference}"
    ).get_env("a")
    env_config.add_config(keys="commands", of_type=list[Command], default=[], desc="commands")

    assert env_config["commands"] == [Command(["echo", expected])]


@pytest.mark.parametrize(
    "values",
    [
        pytest.param(["missing:one two"], id="one-entry"),
        pytest.param(["[testenv:x", "y]missing:one two"], id="later-entry"),
    ],
)
def test_replace_reference_default_keeps_literal_argument(example: EnvConfigCreator, values: list[str]) -> None:
    env_config = example("commands = echo {{values}}")
    env_config.add_constant(keys="values", desc="values", value=values)
    env_config.add_config(keys="commands", of_type=list[Command], default=[], desc="commands")
    assert env_config["commands"] == [Command(["echo", "one two"])]


def test_replace_reference_default_keeps_quoted_posargs(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": '[testenv:a]\npackage = skip\ncommands = echo "{missing{posargs}}"\n'})
    outcome = project.run("c", "-e", "a", "-k", "commands", "--", ":some", "two words")
    outcome.assert_success()
    assert outcome.env_conf("a")["commands"] == [Command(["echo", "some two words"])]


@pytest.mark.parametrize("posarg", [pytest.param("two words", id="space"), pytest.param("two: words", id="colon")])
def test_replace_nested_reference_default_keeps_quoted_posargs(tox_project: ToxProjectCreator, posarg: str) -> None:
    project = tox_project({
        "tox.ini": """
        [vars]
        lookup = [testenv:{posargs}]missing:{posargs}
        [testenv:a]
        package = skip
        commands = echo "{{[vars]lookup}}"
    """
    })
    outcome = project.run("c", "-e", "a", "-k", "commands", "--", posarg)
    outcome.assert_success()
    assert outcome.env_conf("a")["commands"] == [Command(["echo", posarg])]


@pytest.mark.parametrize(
    ("variables", "reference", "posargs"),
    [
        pytest.param(
            "lookup = [testenv:{posargs}",
            "{{[vars]lookup}}",
            ("name]missing:two words",),
            id="posarg",
        ),
        pytest.param(
            "prefix = [testenv:'\nsuffix = name]missing:two words'",
            "{{[vars]prefix}{[vars]suffix}}",
            (),
            id="separate-fragments",
        ),
    ],
)
def test_replace_nested_reference_default_keeps_one_argument(
    tox_project: ToxProjectCreator, variables: str, reference: str, posargs: tuple[str, ...]
) -> None:
    config = f"[vars]\n{variables}\n[testenv:a]\npackage = skip\ncommands = echo {reference}\n"
    outcome = tox_project({"tox.ini": config}).run("c", "-e", "a", "-k", "commands", "--", *posargs)
    outcome.assert_success()
    assert outcome.env_conf("a")["commands"] == [Command(["echo", "two words"])]


def test_replace_section_with_colon_or_dot_in_commands(tox_ini_conf: ToxIniCreator) -> None:
    env_config = tox_ini_conf("""
    [tool:pytest]
    addopts = -ra
    [tool.ruff]
    select = E,F
    [testenv:a]
    commands =
        pytest {[tool:pytest]addopts}
        ruff check --select={[tool.ruff]select}
    """).get_env("a")
    env_config.add_config(keys="commands", of_type=list[Command], default=[], desc="commands")
    assert env_config["commands"] == [Command(["pytest", "-ra"]), Command(["ruff", "check", "--select=E,F"])]


@pytest.mark.parametrize(
    ("override", "expected"),
    [
        pytest.param("testenv.extras=BLUE", "BLUE GREEN", id="replace"),
        pytest.param("testenv.extras+=BLUE", "RED\nBLUE GREEN", id="append"),
    ],
)
def test_override_propagates_through_section_ref(tox_ini_conf: ToxIniCreator, override: str, expected: str) -> None:
    # An override on a base section propagates through a ``{[section]key}`` reference (#3950).
    config = tox_ini_conf(
        dedent("""
            [testenv]
            extras = RED
            [testenv:test]
            extras = {[testenv]extras} GREEN
            """),
        override=[Override(override)],
    )

    env_config = config.get_env("test")
    env_config.add_config(keys="extras", of_type=str, default="", desc="extras")
    assert env_config["extras"] == expected


@pytest.mark.parametrize(
    ("base", "override", "expected"),
    [
        pytest.param("a", "testenv.deps=b @ https://h/b.whl#sha256=00", "b @ https://h/b.whl#sha256=00", id="hash-pin"),
        pytest.param(
            "a",
            "testenv.deps+=b @ git+https://h/r@v1#subdirectory=pkg",
            "a\nb @ git+https://h/r@v1#subdirectory=pkg",
            id="append-fragment",
        ),
        pytest.param("a", "testenv.deps=other: b", "other: b", id="factor-like"),
        pytest.param("other: a", "testenv.deps+=b#c", "b#c", id="append-to-factor-emptied"),
    ],
)
def test_override_through_section_ref_is_literal(
    tox_ini_conf: ToxIniCreator, base: str, override: str, expected: str
) -> None:
    config = tox_ini_conf(
        f"[testenv]\ndeps = {base}\n[testenv:integration]\ndeps = {{[testenv]deps}}", override=[Override(override)]
    )

    env_config = config.get_env("integration")
    env_config.add_config(keys="deps", of_type=str, default="", desc="deps")
    assert env_config["deps"] == expected


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("plain", id="plain"),
        pytest.param("my proj", id="space"),
        pytest.param("my  proj", id="spaces"),
        pytest.param("o'brien", id="single-quote"),
        pytest.param('q"uote', id="double-quote"),
        pytest.param("back\\slash", id="backslash"),
        pytest.param("C:\\my dir\\", id="trailing-backslash"),
        pytest.param(r"\\server\my share", id="unc-path"),
        pytest.param("a#b", id="comment"),
        pytest.param("{env_name}", id="substitution"),
    ],
)
@pytest.mark.parametrize(
    ("config", "expected"),
    [
        pytest.param("c = python {p} -x", "{}", id="bare"),
        pytest.param("c = python {p}/a -x", "{}/a", id="suffix"),
        pytest.param("c = python --opt={p} -x", "--opt={}", id="option"),
        pytest.param("c = python {p}{:}{p} -x", f"{{}}{os.pathsep}{{}}", id="twice"),
        pytest.param('c = python "{p}" -x', "{}", id="double"),
        pytest.param("c = python '{p}/a' -x", "{}/a", id="single"),
        pytest.param('c = python "it\'s {p} !" -x', "it's {} !", id="text"),
        pytest.param("c = python {env:MISSING:{p}/a} -x", "{}/a", id="env-default"),
        pytest.param("c = python {missing:{p}/a} -x", "{}/a", id="key-default"),
        pytest.param("c = python {[base]args} -x\n[base]\nargs = {p}/a", "{}/a", id="reference"),
        pytest.param("c = python '{[base]args}' -x\n[base]\nargs = {p}/a", "{}/a", id="reference-quoted"),
    ],
)
@pytest.mark.parametrize(
    ("of_type", "wrap"),
    [
        pytest.param(Command, lambda command: command, id="command"),
        pytest.param(list[Command], lambda command: [command], id="commands"),
    ],
)
def test_replace_reference_one_argument_of_command(
    example: EnvConfigCreator,
    monkeypatch: pytest.MonkeyPatch,
    value: str,
    config: str,
    expected: str,
    of_type: type[Command | list[Command]],
    wrap: _WrapCommand,
) -> None:
    monkeypatch.delenv("MISSING", raising=False)
    env_config: Final[ConfigSet] = example(config)
    env_config.add_constant(keys="p", desc="p", value=value)
    env_config.add_config(keys="c", of_type=of_type, default=None, desc="c")
    assert env_config["c"] == wrap(Command(args=["python", expected.replace("{}", value), "-x"]))


class _WrapCommand(Protocol):
    def __call__(self, command: Command) -> Command | list[Command]: ...


@pytest.mark.parametrize(
    ("value", "config", "expected"),
    [
        pytest.param(Path("a b"), "{p}", ["a b"], id="path"),
        pytest.param(["a b", Path("c d")], "{p}", ["a b", "c d"], id="list"),
        pytest.param(["a b", Path("c d")], "'{p}'", ["a b c d"], id="list-quoted"),
        pytest.param({"a b"}, "{p}", ["a b"], id="set"),
        pytest.param([], "{p}", [], id="list-empty"),
        pytest.param("", "{p}", [], id="str-empty"),
        pytest.param([Command(["a b", "c"])], "{p}", ["a b", "c"], id="commands"),
        pytest.param(
            [Requirement('a; os_name != "b c"'), Requirement("d>=1")],
            "{p}",
            ['a; os_name != "b c"', "d>=1"],
            id="requirements",
        ),
        pytest.param(["a\n-y", Path("c")], "{p}", ["a -y", "c"], id="list-line-break"),
    ],
)
def test_replace_reference_arguments_of_command(
    example: EnvConfigCreator,
    value: str | Path | list[str | Path | Command | Requirement] | set[str],
    config: str,
    expected: list[str],
) -> None:
    env_config: Final[ConfigSet] = example(f"c = python {config} -x")
    env_config.add_constant(keys="p", desc="p", value=value)
    env_config.add_config(keys="c", of_type=list[Command], default=[], desc="c")
    assert env_config["c"] == [Command(args=["python", *expected, "-x"])]


@pytest.mark.parametrize(
    "reference", [pytest.param("{requires}", id="local"), pytest.param("{[tox]requires}", id="core")]
)
def test_replace_requires_reference_keeps_substituted_requirement(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, reference: str
) -> None:
    monkeypatch.setenv("MIN_TOX", '4; os_name in "--pre"')
    config: Final[str] = f"[tox]\nrequires = tox>={{env:MIN_TOX}}\n[testenv:a]\ncommands = pip download {reference}"
    outcome: Final[ToxRunOutcome] = tox_project({"tox.ini": config}).run("c", "-e", "a", "-k", "commands")
    outcome.assert_success()
    assert [command.args for command in outcome.env_conf("a")["commands"]] == [
        ["pip", "download", 'tox>=4; os_name in "--pre"', "tox"]
    ]


@pytest.mark.parametrize(
    ("source", "suffix"),
    [
        pytest.param("a b", "a b", id="space"),
        pytest.param(r"a\#b", "a#b", id="hash"),
        pytest.param(r"a \#b", "a #b", id="space-and-hash"),
    ],
)
def test_replace_reference_to_path_setting_one_argument_of_command(
    example: EnvConfigCreator, tmp_path: Path, source: str, suffix: str
) -> None:
    env_config: Final[ConfigSet] = example(f"p = {{tox_root}}/{source}\nc = python {{p}}/c -x")
    env_config.add_config(keys="p", of_type=Path, default=Path(), desc="p")
    env_config.add_config(keys="c", of_type=list[Command], default=[], desc="c")
    assert env_config["c"] == [Command(args=["python", f"{tmp_path / 'c' / suffix}/c", "-x"])]


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        pytest.param("python {p} -x", ["python", "a -y", "-x"], id="within"),
        pytest.param("python {p}", ["python", "a -y"], id="line-end"),
        pytest.param("python --opt={p} -x", ["python", "--opt=a -y", "-x"], id="option"),
        pytest.param("python {p} {p}", ["python", "a -y", "a -y"], id="twice"),
    ],
)
def test_replace_reference_to_path_with_line_break_one_argument_of_command(
    example: EnvConfigCreator, config: str, expected: list[str]
) -> None:
    env_config: Final[ConfigSet] = example(f"c = {config}")
    env_config.add_constant(keys="p", desc="p", value=Path("a\n-y"))
    env_config.add_config(keys="c", of_type=list[Command], default=[], desc="c")
    assert env_config["c"] == [Command(args=expected)]


def test_replace_reference_to_str_setting_is_command_text(example: EnvConfigCreator) -> None:
    env_config: Final[ConfigSet] = example("p = -a 'b c'\nc = python {p} -x")
    env_config.add_config(keys="p", of_type=str, default="", desc="p")
    env_config.add_config(keys="c", of_type=list[Command], default=[], desc="c")
    assert env_config["c"] == [Command(args=["python", "-a", "b c", "-x"])]


@pytest.mark.parametrize(
    ("of_type", "expected"),
    [
        pytest.param(str, "k=a 'b/c", id="str"),
        pytest.param(Path, Path("k=a 'b/c"), id="path"),
        pytest.param(list[str], ["k=a 'b/c"], id="list"),
        pytest.param(dict[str, str], {"k": "a 'b/c"}, id="dict"),
    ],
)
def test_replace_reference_as_is_outside_command(
    example: EnvConfigCreator,
    of_type: type[str | Path | list[str] | dict[str, str]],
    expected: str | Path | list[str] | dict[str, str],
) -> None:
    env_config: Final[ConfigSet] = example("o = k={p}/c")
    env_config.add_constant(keys="p", desc="p", value=Path("a 'b"))
    env_config.add_config(keys="o", of_type=of_type, default=None, desc="o")
    assert env_config["o"] == expected


@pytest.mark.parametrize(
    ("config", "section", "content"),
    [
        pytest.param("tox.ini", "testenv:py", "", id="ini"),
        pytest.param("tox.toml", "env.py", "[env_run_base]", id="toml"),
    ],
)
@pytest.mark.parametrize(
    ("key", "wrap"),
    [
        pytest.param("commands", lambda command: [command], id="commands"),
        pytest.param("list_dependencies_command", lambda command: command, id="single-command"),
    ],
)
def test_replace_reference_one_argument_of_command_override(
    tox_project: ToxProjectCreator,
    config: str,
    section: str,
    content: str,
    key: str,
    wrap: _WrapCommand,
) -> None:
    project: Final[ToxProject] = tox_project({config: content})
    override: Final[str] = f"{section}.{key}=python {{work_dir}}{{/}}a -x"
    outcome: Final[ToxRunOutcome] = project.run("c", "-e", "py", "-k", key, "--workdir", "w d", "-x", override)
    outcome.assert_success()
    assert outcome.env_conf("py")[key] == wrap(Command(args=["python", str(project.path / "w d" / "a"), "-x"]))


@pytest.mark.parametrize(
    ("section", "setting", "reference", "overrides", "expected"),
    [
        pytest.param("testenv", "setenv = A=1", "{[testenv]set_env}", [], "A=1", id="new-name-of-old"),
        pytest.param("testenv", "set_env = A=1", "{[testenv]setenv}", [], "A=1", id="old-name-of-new"),
        pytest.param("testenv", "set_env = A=1", "{[testenv]setenv:none}", [], "A=1", id="default-unused"),
        pytest.param("testenv", "base_python = python3", "{[testenv]basepython}", [], "python3", id="other-key"),
        pytest.param("testenv", "", "{[testenv]setenv:none}", [], "none", id="default-when-unset"),
        pytest.param(
            "testenv",
            "base_python = python3",
            "{[testenv]base_python}",
            ["-x", "testenv.basepython=pypy3", "-x", "testenv.base_python+=-dev"],
            "pypy3",
            id="overrides-grouped-by-name-as-loaded",
        ),
        pytest.param(
            "testenv:x", "change_dir = a: from_x", "{[testenv:x]changedir}", [], "from_x", id="known-env-as-main-name"
        ),
    ],
)
def test_replace_section_reference_reads_key_aliases(
    tox_project: ToxProjectCreator, section: str, setting: str, reference: str, overrides: list[str], expected: str
) -> None:
    project = tox_project({
        "tox.ini": dedent(f"""\
            [tox]
            env_list = a, x
            [{section}]
            {setting}
            [testenv:a]
            description = {reference}
            """)
    })

    outcome = project.run("c", "-e", "a", "-k", "description", *overrides)

    outcome.assert_success()
    assert outcome.out == f"[testenv:a]\ndescription = {expected}\n"


_PYPROJECT: Final[str] = dedent("""\
    [build-system]
    requires = ["hatchling"]
    build-backend = "hatchling.build"
    """)


@pytest.mark.parametrize(
    ("section", "setting", "reference", "expected"),
    [
        pytest.param("pkgenv", "package_root = sub", "{[pkgenv]setupdir}", "sub", id="alias-of-package-env"),
        pytest.param(
            "testenv", "use_develop = false", "{[testenv]usedevelop}", "{[testenv]usedevelop}", id="alias-of-run-env"
        ),
    ],
)
def test_replace_section_reference_from_package_env_takes_its_own_aliases(
    tox_project: ToxProjectCreator, section: str, setting: str, reference: str, expected: str
) -> None:
    project = tox_project({
        "tox.ini": dedent(f"""\
            [tox]
            env_list = a
            [{section}]
            {setting}
            [testenv:.pkg]
            set_env = U={reference}
            """),
        "pyproject.toml": _PYPROJECT,
    })

    outcome = project.run("c", "-e", "a,.pkg", "-k", "set_env")

    outcome.assert_success()
    assert outcome.env_conf(".pkg")["set_env"].load("U") == expected


@pytest.mark.parametrize("other_env", [pytest.param("", id="alone"), pytest.param("[testenv:b]", id="after-other-env")])
def test_replace_section_reference_aliases_ignore_load_order(tox_project: ToxProjectCreator, other_env: str) -> None:
    project = tox_project({
        "tox.ini": dedent(f"""\
            [tox]
            env_list = a
            [testenv]
            package_root = sub
            {other_env}
            [testenv:a]
            package = skip
            description = X{{[testenv]setupdir:unset}}X
            """),
        "pyproject.toml": _PYPROJECT,
    })

    outcome = project.run("l")

    outcome.assert_success()
    assert "a -> XunsetX" in outcome.out.splitlines()


@pytest.mark.parametrize(
    ("setting", "reference", "expected"),
    [
        pytest.param(
            "package_env = custom_pkg",
            "{[testenv]isolated_build_env}",
            "{[testenv]isolated_build_env}",
            id="core-alias-of-env-key-in-env",
        ),
        pytest.param("envlist = b", "{[testenv]env_list}", "{[testenv]env_list}", id="core-alias-in-env"),
        pytest.param("", "{[tox]envlist}", "a", id="core-alias-in-core"),
    ],
)
def test_replace_section_reference_takes_aliases_of_section_kind(
    tox_project: ToxProjectCreator, setting: str, reference: str, expected: str
) -> None:
    project = tox_project({
        "tox.ini": dedent(f"""\
            [tox]
            env_list = a
            [testenv]
            {setting}
            [testenv:a]
            description = X{reference}X
            """),
        "pyproject.toml": _PYPROJECT,
    })

    outcome = project.run("c", "-e", "a", "-k", "description")

    outcome.assert_success()
    assert outcome.out == f"[testenv:a]\ndescription = X{expected}X\n"


def test_replace_section_reference_keeps_key_in_other_section(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.ini": dedent("""\
            [tox]
            env_list = a
            [vars]
            setenv = A=1
            [testenv:a]
            description = {[vars]set_env:none}
            """)
    })

    outcome = project.run("c", "-e", "a", "-k", "description")

    outcome.assert_success()
    assert outcome.out == "[testenv:a]\ndescription = none\n"
