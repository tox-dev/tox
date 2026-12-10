from __future__ import annotations

import re
from itertools import chain, product
from timeit import repeat
from typing import Final

import pytest

from tox.util.redact import redact_argv, redact_text, redact_value


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        pytest.param("API_TOKEN", "******", id="api-token"),
        pytest.param("PASSWORD", "******", id="password-keyword"),
        pytest.param("MY_SECRET_THING", "******", id="embedded-secret"),
        pytest.param("MY\nSECRET_THING", "******", id="newline-before-secret"),
        pytest.param("MY\r\nSECRET_THING", "******", id="crlf-before-secret"),
        pytest.param("FOO", "secret", id="non-matching"),
        pytest.param("PATH", "secret", id="path"),
    ],
)
def test_redact_value_matches_secret_keywords(name: str, expected: str) -> None:
    assert redact_value(name, "secret") == expected


def test_redact_value_preserves_length() -> None:
    assert redact_value("API_KEY", "abcde") == "*****"


def test_redact_argv_masks_inline_value_for_secret_flag() -> None:
    result = redact_argv(["pytest", "--token=hunter2", "tests"])
    assert result == ["pytest", "--token=*******", "tests"]


def test_redact_argv_masks_short_flag() -> None:
    result = redact_argv(["foo", "-key=abc"])
    assert result == ["foo", "-key=***"]


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        pytest.param(
            "demo-pkg @ https://user:pass@example.invalid/demo.whl",
            "demo-pkg @ https://*********@example.invalid/demo.whl",
            id="direct-url",
        ),
        pytest.param(
            "git+ssh://git@example.invalid/repo.git",
            "git+ssh://***@example.invalid/repo.git",
            id="username-only",
        ),
        pytest.param(
            "https://user:p@ss@example.invalid/demo.whl",
            "https://*********@example.invalid/demo.whl",
            id="at-in-password",
        ),
        pytest.param(
            "--url=https://u:token=abc@host",
            "--url=https://***********@host",
            id="option-value",
        ),
        pytest.param(
            "https://a:b@one.invalid, https://c:d@two.invalid",
            "https://***@one.invalid, https://***@two.invalid",
            id="multiple-urls",
        ),
        pytest.param(
            "--proxy=http://CORP/jane:hunter2@host:1",
            "--proxy=http://*****************@host:1",
            id="slash-in-user",
        ),
        pytest.param("http://ci?jane:hunter2@host", "http://***************@host", id="question-mark-in-user"),
        pytest.param(
            "http://jane_corp.example#EXT#@tenant.invalid:hunter2@host",
            "http://*********************************************@host",
            id="hash-and-at-in-user",
        ),
        pytest.param("http://ci:ab/cd@host", "http://********@host", id="slash-in-password"),
        pytest.param("postgresql://app:ab#cd@host/db", "postgresql://*********@host/db", id="hash-in-password"),
        pytest.param("http://Jane Doe:hunter2@host", "http://****************@host", id="space-in-user"),
        pytest.param("http://ci:hun\tter2@host", "http://***********@host", id="tab-in-password"),
        pytest.param("http://ci:hunter2\n@host", "http://***********@host", id="newline-after-password"),
        pytest.param(
            "http://CORP/jane:a/b@c?d@host/x@v1",
            "http://*****************@host/x@v1",
            id="delimiters-and-at-in-both",
        ),
        pytest.param(
            "https://example.invalid:8443/path@version",
            "https://*************************@version",
            id="port-and-at-in-path",
        ),
        pytest.param(
            "git+ssh://git@gitlab.invalid:2222/org/repo@v1",
            "git+ssh://********************************@v1",
            id="user-port-and-at-in-path",
        ),
    ],
)
def test_redact_argv_masks_url_userinfo(token: str, expected: str) -> None:
    assert redact_argv([token]) == [expected]


def test_redact_argv_leaves_innocuous_flags_alone() -> None:
    result = redact_argv(["pytest", "-k", "test_foo", "--cov=tox"])
    assert result == ["pytest", "-k", "test_foo", "--cov=tox"]


def test_redact_argv_does_not_mask_space_separated_value() -> None:
    # A command parser is needed to tell whether the next argument is this flag's value.
    assert redact_argv(["app", "--token", "hunter2"]) == ["app", "--token", "hunter2"]


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        pytest.param("--ref=it's --token=abc", "--ref=it's --token=***", id="after-flag"),
        pytest.param("it's --token=abc", "it's --token=***", id="after-positional"),
        pytest.param("-x\n--token=abc", "-x\n--token=***", id="after-line-break"),
        pytest.param("tool --token=abc | tee out", "tool --token=*************", id="script"),
        pytest.param("tool '--token=abc'", "tool '--token=****", id="quoted-script"),
        pytest.param("--tool-args=--token=abc", "--tool-args=--token=***", id="nested-flag"),
        pytest.param("--ref=main --password=a b", "--ref=main --password=***", id="mask-to-end"),
        pytest.param(
            "demo-pkg @ https://user:pass@example.invalid/x --token=abc",
            "demo-pkg @ https://*********@example.invalid/x --token=***",
            id="url-before-secret-flag",
        ),
        pytest.param(
            "https://host:80/x;--password=p@ssword",
            "https://*****************************",
            id="secret-flag-under-url-mask",
        ),
        pytest.param("badoverride;--password=hunter2", "badoverride;--password=*******", id="semicolon-delimiter"),
        pytest.param("--password=hun;ter2", "--password=********", id="semicolon-value"),
        pytest.param("--password;extra=foo", "--password;extra=***", id="semicolon-flag-name"),
        pytest.param(
            "--args=--stage=prod,--api-token=abc", "--args=--stage=prod,--api-token=***", id="comma-after-flag"
        ),
        pytest.param("--args=job.py,--api-token=abc", "--args=job.py,--api-token=***", id="comma-after-positional"),
        pytest.param("--opts=--stage=prod:--api-token=abc", "--opts=--stage=prod:--api-token=***", id="colon"),
        pytest.param("--set=args={--api-token=abc}", "--set=args={--api-token=****", id="brace"),
        pytest.param("--run=(--api-token=abc)", "--run=(--api-token=****", id="parenthesis"),
        pytest.param("--opts=[--api-token=abc]", "--opts=[--api-token=****", id="bracket"),
        pytest.param("--run=x&&--api-token=abc", "--run=x&&--api-token=***", id="ampersand"),
        pytest.param("--run=x|--api-token=abc", "--run=x|--api-token=***", id="pipe"),
        pytest.param("'a\\n--token=abc'", "'a\\n--token=****", id="after-escaped-line-feed"),
        pytest.param("'a\\x0b--token=abc'", "'a\\x0b--token=****", id="after-escaped-vertical-tab"),
        pytest.param("'a\\u2028--token=abc'", "'a\\u2028--token=****", id="after-escaped-line-separator"),
    ],
)
def test_redact_argv_masks_secret_flag_inside_token(token: str, expected: str) -> None:
    assert redact_argv([token]) == [expected]


@pytest.mark.parametrize(
    "token",
    [
        pytest.param("tests/test_api.py::test[a=b]", id="test-id"),
        pytest.param("key=1", id="assignment"),
        pytest.param("--ref=token --cov=tox", id="innocuous-flags"),
        pytest.param("--ref=u:token=abc@host", id="keyword-inside-value"),
        pytest.param("https://example.invalid/path@version", id="at-in-path"),
        pytest.param("https://example.invalid?email=user@example.org", id="at-in-query"),
        pytest.param("git+file:///C:/repo@main", id="drive-path"),
        pytest.param("curl https://example.org/health && echo ok: done && git log --format=%an@%h", id="script-path"),
        pytest.param("curl https://example.org && echo ok: done && git log --format=%an@%h", id="script-both-sides"),
        pytest.param("a @ https://example.invalid/a.whl, b @ https://example.invalid/b@v1", id="joined-requirements"),
        pytest.param("--deselect=tests/test_a.py::test[--token=1]", id="flag-inside-word"),
        pytest.param("--args=prod,build-token=abc", id="dash-inside-word-after-comma"),
        pytest.param("https://example.invalid/group/-/raw?token=abc", id="dash-url-path-segment"),
        pytest.param("C:\\new\\x-token=1", id="backslash-escape-not-whitespace"),
    ],
)
def test_redact_argv_leaves_token_without_secret_flag_alone(token: str) -> None:
    assert redact_argv([token]) == [token]


def test_redact_argv_returns_new_list() -> None:
    original = ["pytest", "--token=abc"]
    result = redact_argv(original)
    assert result is not original
    assert original == ["pytest", "--token=abc"]


def test_redact_argv_empty() -> None:
    assert redact_argv([]) == []


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        pytest.param(["app", "--prod\n-token=hunter2"], ["app", "--prod\n-token=*******"], id="newline-before-keyword"),
        pytest.param(["app", "--a\nb\nsecret=x"], ["app", "--a\nb\nsecret=*"], id="two-newlines"),
        pytest.param(["app", "--\napi-key=v"], ["app", "--\napi-key=*"], id="leading-newline"),
        pytest.param(["app", "--a\r\nb\r\nsecret=x"], ["app", "--a\r\nb\r\nsecret=*"], id="crlf"),
        pytest.param(["app", "bad;--a\nsecret=x"], ["app", "bad;--a\nsecret=*"], id="semicolon-and-newline"),
    ],
)
def test_redact_argv_masks_when_a_newline_precedes_the_keyword(argv: list[str], expected: list[str]) -> None:
    assert redact_argv(argv) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            "value 'run --token=abc' cannot be transformed",
            "value 'run --token=**** cannot be transformed",
            id="inline-flag",
        ),
        pytest.param("bad https://user:pw@host/x  here", "bad https://*******@host/x  here", id="url-keeps-spacing"),
        pytest.param("nothing secret here", "nothing secret here", id="plain"),
    ],
)
def test_redact_text(text: str, expected: str) -> None:
    assert redact_text(text) == expected


@pytest.mark.parametrize(
    "piece",
    [
        pytest.param(";-", id="semicolon-dash"),
        pytest.param("\n-", id="newline-dash"),
        pytest.param("a", id="scheme-letters"),
    ],
)
def test_redact_argv_time_grows_linearly_with_token_length(piece: str) -> None:
    small, large = (f"{piece * count}@" for count in (1_000, 16_000))
    # The fastest of several runs ignores scheduler pauses; a 16 times longer token costs about 16 times more when
    # masking is linear and about 256 times more when every dash or letter restarts a scan to the end of the token.
    small_time, large_time = (
        min(repeat(lambda token=token: redact_argv([token]), number=1)) for token in (small, large)
    )
    assert large_time / small_time < 64


def test_redact_argv_masks_like_patterns_that_try_every_start() -> None:
    # The patterns try only the start of each run of flag or scheme characters; that must mask exactly what trying
    # every dash and letter masks, here for every mix of three pieces the cases above are built from.
    pieces = ["--key", "-x", ";-x", "key;", "=v", "\n", "\r", " ", "'", "a://", "1", "u:p@", "w[", "\\n", ":", "/", "@"]
    tokens = ["".join(combination) for combination in product(pieces, repeat=3)]
    assert [token for token in tokens if redact_argv([token]) != [_reference_redact(token)]] == []


def _reference_redact(token: str) -> str:
    end = token.rfind("@") + 1
    redacted = (
        _REFERENCE_URL_USERINFO_REGEX.sub(
            lambda match: f"{match['scheme']}{'*' * len(match['userinfo'])}@", token[:end]
        )
        + token[end:]
    )
    mask_from = min(
        (
            match.end()
            for match in chain(
                _REFERENCE_INLINE_FLAG_REGEX.finditer(token), _REFERENCE_INLINE_FLAG_REGEX.finditer(redacted)
            )
            if redact_value(match.group(), "x") == "*"
        ),
        default=len(redacted),
    )
    return f"{redacted[:mask_from]}{'*' * (len(redacted) - mask_from)}"


_REFERENCE_INLINE_FLAG_REGEX: Final[re.Pattern[str]] = re.compile(
    r"""
    (?:
        (?<! [\w\-/] )        # not inside a word, after a dash, or in a URL path segment
        (?<! \w\[ )           # not in a bracketed test id
        | (?<= \\[tnr] )      # or after escaped whitespace
        | (?<= \\x (?: 0[bc] | 1[c-f] | 85 | a0 ) )
        | (?<= \\u (?: 1680 | 200[0-9a] | 202[89f] | 205f | 3000 ) )
    )
    -                         # the dash that starts the flag, tried at every dash
    (?: [^\s'"=] | [\r\n] )*  # the flag name
    =                         # the equals sign that ends the flag
    """,
    re.VERBOSE,
)
_REFERENCE_URL_USERINFO_REGEX: Final[re.Pattern[str]] = re.compile(
    r"""
    (?P<scheme> [a-zA-Z] [a-zA-Z0-9+.-]* :// )  # the URL scheme, tried at every letter
    (?P<userinfo>
        (?! / [a-zA-Z] : / )                     # not a drive path
        (?:
            [^:\s]* : [^@\s]*                    # the user and password
            | [^:/]* : [^@/\s]*                  # whitespace in the user, with no /
            | [^:/\s]* : [^@/]*                  # whitespace in the password, with no /
        )
        (?: @ [^/\s]* )?                         # the rest of a password holding @
        |
        [^/?#\s]+                                # a user without a password
    )
    @                                            # the separator before the host
    """,
    re.VERBOSE,
)
