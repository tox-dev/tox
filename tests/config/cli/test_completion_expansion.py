from __future__ import annotations

import pytest
from argcomplete.lexers import split_line

from tox.config.cli.completion import expand_completion_line


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        pytest.param("~", "/home/with spaces", id="bare-tilde"),
        pytest.param("~/p", "/home/with spaces/p", id="tilde"),
        pytest.param("--root=~/p", "--root=~/p", id="joined-tilde"),
        pytest.param("-c~/p", "-c~/p", id="attached-tilde"),
        pytest.param("'~'/p", "~/p", id="quoted-tilde"),
        pytest.param("project#1/file", "project#1/file", id="hash-in-word"),
        pytest.param('"project$/file"', "project$/file", id="literal-dollar"),
        pytest.param("$PROJECT/p", "selected/p", id="variable"),
        pytest.param('--conf="${PROJECT}"/p', "--conf=selected/p", id="quoted-braced-variable"),
        pytest.param("'$PROJECT'", "$PROJECT", id="single-quoted-variable"),
        pytest.param(r"\$PROJECT", "$PROJECT", id="escaped-variable"),
        pytest.param(r'"\$PROJECT"', "$PROJECT", id="escaped-variable-in-double-quotes"),
        pytest.param(r'"\p"', r"\p", id="ordinary-backslash-in-double-quotes"),
        pytest.param('"$SPECIAL"', """a'"\\$OTHER*?[] b""", id="literal-value"),
        pytest.param('"a*[b]"', "a*[b]", id="quoted-glob"),
        pytest.param('"a\\\nb"', "ab", id="line-continuation-in-double-quotes"),
    ],
)
def test_expanded_word(monkeypatch: pytest.MonkeyPatch, expression: str, expected: str) -> None:
    monkeypatch.setenv("HOME", "/home/with spaces")
    monkeypatch.setenv("PROJECT", "selected")
    monkeypatch.setenv("SPECIAL", """a'"\\$OTHER*?[] b""")

    expanded = expand_completion_line(f"tox -c {expression} -e ")

    assert expanded is not None
    assert split_line(expanded)[3] == ["tox", "-c", expected, "-e"]


@pytest.mark.parametrize(
    "expression",
    [
        pytest.param("#comment", id="shell-comment"),
        pytest.param("$'quoted'", id="ansi-c-quote"),
        pytest.param("${PROJECT:-default}", id="shell-default"),
        pytest.param("$ABSENT", id="unknown-variable"),
        pytest.param("$EMPTY", id="unquoted-empty"),
        pytest.param("$SPACES", id="unquoted-whitespace"),
        pytest.param("$GLOB", id="unquoted-glob-from-variable"),
        pytest.param("~user/p", id="named-home"),
        pytest.param('~"suffix"', id="quoted-tilde-suffix"),
        pytest.param("~/p*", id="glob-after-tilde"),
        pytest.param("proj[123]", id="glob"),
        pytest.param("`name`", id="backticks"),
        pytest.param("$(name)", id="command-substitution"),
        pytest.param("\\", id="unfinished-escape"),
    ],
)
def test_ambiguous_word(monkeypatch: pytest.MonkeyPatch, expression: str) -> None:
    monkeypatch.setenv("HOME", "/home/user")
    monkeypatch.delenv("ABSENT", raising=False)
    monkeypatch.setenv("EMPTY", "")
    monkeypatch.setenv("SPACES", "a b")
    monkeypatch.setenv("GLOB", "project*")

    assert expand_completion_line(f"tox -c {expression}") is None


@pytest.mark.parametrize("separator", [pytest.param("--", id="bare"), pytest.param("'-'-", id="partly-quoted")])
def test_shell_expression_after_posargs(monkeypatch: pytest.MonkeyPatch, separator: str) -> None:
    monkeypatch.setenv("PROJECT", "selected")

    assert (
        expand_completion_line(f"tox -c $PROJECT {separator} ${{OTHER:-default}}")
        == "tox -c selected -- ${OTHER:-default}"
    )
