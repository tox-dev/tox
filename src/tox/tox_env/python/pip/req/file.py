"""Adapted from the pip code base."""

from __future__ import annotations

__lazy_modules__ = [
    "argparse",
    "base64",
    "http.client",
    "locale",
    "packaging.requirements",
    "pathlib",
    "shlex",
    "tox.config.loader.str_convert",
    "tox.util.redact",
    "urllib.parse",
    "urllib.request",
    f"{__spec__.parent}.args",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.util",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

import codecs
import locale
import os
import re
import shlex
import sys
import urllib.parse
from argparse import ArgumentParser, Namespace
from base64 import b64encode
from collections.abc import Iterator, Mapping
from http.client import HTTPException
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, Any, Final, Protocol, cast
from urllib.request import Request, urlopen

from packaging.requirements import InvalidRequirement, Requirement

from tox.config.loader.str_convert import StrConvert
from tox.util.redact import redact_argv, redact_value
from tox.util.typing_compat import override

from .args import build_parser
from .util import VCS, check_url_directory, get_url_scheme, handle_binary_option, is_url, reads_as_path, url_to_path

if TYPE_CHECKING:
    from io import BufferedIOBase

# Restrict ``${NAME}`` to uppercase letters, digits, and ``_`` to avoid partial expansion and platform differences.
_ENV_VAR_RE: Final[re.Pattern[str]] = re.compile(
    r"""
    (?P<var>
        \$ \{               # dollar sign and opening brace
        (?P<name> [A-Z0-9_]+ )  # POSIX variable name
        \}                  # closing brace
    )
    """,
    re.VERBOSE,
)
_SCHEME_RE: Final[re.Pattern[str]] = re.compile(
    r"""
    ^                       # start of string
    ( http | https | file ) # URL scheme
    :                       # colon
    """,
    re.VERBOSE | re.IGNORECASE,
)
_ANY_SCHEME_RE: Final[re.Pattern[str]] = re.compile(
    r"""
    ^                                       # start of string
    (?P<scheme> [a-z] [a-z0-9+.-]+ )        # URL scheme, two or more characters so a drive letter does not match
    ://                                     # authority separator
    """,
    re.VERBOSE | re.IGNORECASE,
)
_BOMS: Final[tuple[tuple[bytes, str], ...]] = (
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF32_BE, "utf-32-be"),
    (codecs.BOM_UTF32_LE, "utf-32-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
)
_ENCODING_RE: Final[re.Pattern[bytes]] = re.compile(rb"coding[:=]\s*([-\w.]+)")
_COMMENT_RE: Final[re.Pattern[str]] = re.compile(
    r"""
    # A requirement-file path can contain an escaped space before #.
    ( ^ | (?<! \\ ) \s+ )
    \# .* $        # hash followed by anything to end
    """,
    re.VERBOSE,
)
_EXTRA_PATH: Final[re.Pattern[str]] = re.compile(
    r"""
    (?P<path> .* )                  # path portion
    \[                              # opening bracket
    (?P<extras> [-._,\s a-zA-Z0-9]* )  # extras list
    ]                               # closing bracket
    """,
    re.VERBOSE,
)
_EXTRA_ELEMENT: Final[re.Pattern[str]] = re.compile(
    r"""
    [a-zA-Z0-9]*       # optional leading alphanumeric
    [-._a-zA-Z0-9]     # at least one valid extra char
    """,
    re.VERBOSE,
)
# pip reads the text up to the first ";", "@" or ":" before it looks for a path separator
_PLAIN_FOLDER: Final[re.Pattern[str]] = re.compile(
    r"""
    [\w.]          # not an option, a comment, or whitespace pip would strip
    [\w.# +-]*     # no marker, URL, extra or version syntax
    """,
    re.VERBOSE,
)
_VERSION_SPECIFIER: Final[re.Pattern[str]] = re.compile(
    r"""
    [><=!~] =   # two-char operators: >=, <=, ==, !=, ~=
    | ===?      # === or ==
    | [><]      # single-char operators: > or <
    """,
    re.VERBOSE,
)
ReqFileLines = Iterator[tuple[int, str]]
"""The lines of a requirements file, each with its line number."""

_DEFAULT_INDEX_URL: Final[str] = "https://pypi.org/simple"
_HTTP_BODY_TIMEOUT: Final[int] = 120
_MIN_SECRET_RUN_IN_WORD: Final[int] = 4


class RequirementsFile:
    """A requirements file, with the requirements, options and constraints it declares.

    :param path: the path of the requirements file
    :param constraint: whether the file lists constraints, rather than requirements
    :param environment_provider: the provider of the environment variables the file can expand

    """

    def __init__(
        self,
        path: Path,
        constraint: bool,  # ruff:ignore[boolean-annotated-positional-parameter]  # keeps the signature
        environment_provider: EnvironmentProvider | None = None,
    ) -> None:
        self._path = path
        self._environment_provider: Final[EnvironmentProvider | None] = environment_provider
        self._is_constraint: bool = constraint
        self._opt = Namespace()
        self._requirements: list[ParsedRequirement] | None = None
        self._as_root_args: list[str] | None = None
        self._parser_private: ArgumentParser | None = None
        self._secrets: Final[dict[str, str]] = {}
        self._secret_parts: Final[set[str]] = set()

    @override
    def __str__(self) -> str:
        return f"{'-c' if self.is_constraint else '-r'} {self.path}"

    @property
    def is_constraint(self) -> bool:
        """Whether the file lists constraints, rather than requirements."""
        return self._is_constraint

    @property
    def path(self) -> Path:
        """The path of the requirements file."""
        return self._path

    @property
    def options(self) -> Namespace:
        """The options the file sets."""
        self._ensure_requirements_parsed()
        return self._opt

    def _ensure_requirements_parsed(self) -> None:
        if self._requirements is None:
            self._requirements = self._parse_requirements(opt=self._opt, recurse=True)

    def _parse_requirements(  # keeps the signature
        self,
        opt: Namespace,
        recurse: bool,  # ruff:ignore[boolean-annotated-positional-parameter]  # keeps the signature
    ) -> list[ParsedRequirement]:
        result: list[ParsedRequirement] = []
        found: set[str] = set()
        for parsed_line in self._parse_and_recurse(str(self._path), self.is_constraint, recurse):
            if parsed_line.is_requirement:
                parsed_req = self._handle_requirement_line(parsed_line)
                if isinstance(requirement := parsed_req.requirement, Requirement):
                    argument = str(requirement) if parsed_req.from_file == str(self.path) else parsed_line.requirement
                    check_url_directory(requirement, argument, self.path.parent)
                if (key := str(parsed_req)) not in found:
                    found.add(key)
                    result.append(parsed_req)
            else:
                self._merge_option_line(opt, parsed_line.opts, parsed_line.filename)
        result.sort(key=self._key_func)
        return result

    def _parse_and_recurse(
        self,
        filename: str,
        constraint: bool,  # ruff:ignore[boolean-annotated-positional-parameter]  # keeps the signature
        recurse: bool,  # ruff:ignore[boolean-annotated-positional-parameter]  # keeps the signature
        include_chain: tuple[str, ...] = (),
    ) -> Iterator[_ParsedLine]:
        for line in self._parse_file(filename, constraint):
            if not line.is_requirement and (line.opts.requirements or line.opts.constraints):
                if line.opts.requirements:  # parse a nested requirements file
                    nested_constraint, req_path = False, line.opts.requirements[0]
                else:
                    nested_constraint, req_path = True, line.opts.constraints[0]
                req_path = self._resolve_include(filename, req_path)
                if recurse:
                    # internal access within the requirements parser
                    yield from self._req_parser._parse_and_recurse(  # ruff:ignore[private-member-access]
                        req_path, nested_constraint, recurse, self._extend_include_chain(req_path, include_chain)
                    )
                    continue
            yield line

    def _parse_file(  # keeps the signature
        self,
        url: str,
        constraint: bool,  # ruff:ignore[boolean-annotated-positional-parameter]  # keeps the signature
    ) -> Iterator[_ParsedLine]:
        for line_number, line in self._pre_process(self._get_file_content(url)):
            args_str, opts = self._parse_line(line)
            yield _ParsedLine(url, line_number, args_str, opts, constraint)

    def _pre_process(self, content: str) -> ReqFileLines:
        # Split, filter, and join lines, and return a line iterator.
        #
        # :param content: the content of the requirements file
        lines_enum: ReqFileLines = enumerate(content.splitlines(), start=1)
        lines_enum = self._join_lines(lines_enum)
        lines_enum = self._ignore_comments(lines_enum)
        return self._expand_env_variables(lines_enum)

    @staticmethod
    def _join_lines(lines_enum: ReqFileLines) -> ReqFileLines:
        # Join a line ending in ``\\`` with the previous line (except when following comments).
        #
        # The joined line takes on the index of the first line.
        new_line: list[str] = []
        primary_line_number = None
        for line_number, line in lines_enum:
            if not line.endswith("\\") or _COMMENT_RE.match(line):
                if _COMMENT_RE.match(line):
                    line = f" {line}"  # ruff:ignore[redefined-for-or-with-target] # this ensures comments are always matched later
                if new_line:
                    new_line.append(line)
                    assert primary_line_number is not None  # ruff:ignore[assert]  # invariant, narrows type
                    yield primary_line_number, "".join(new_line)
                    new_line = []
                else:
                    yield line_number, line
            else:
                if not new_line:  # pragma: no branch  # other outcome untested
                    primary_line_number = line_number
                new_line.append(line.strip("\\"))
        # last line contains \
        if new_line:
            assert primary_line_number is not None  # ruff:ignore[assert]  # invariant, narrows type
            yield primary_line_number, "".join(new_line)

    @staticmethod
    def _ignore_comments(lines_enum: ReqFileLines) -> ReqFileLines:
        # Strips comments and filter empty lines.
        for line_number, line in lines_enum:
            if processed_line := _COMMENT_RE.sub("", line).strip():
                yield line_number, processed_line

    def _expand_env_variables(self, lines_enum: ReqFileLines) -> ReqFileLines:
        environment: Mapping[str, str] | None = None

        def expand(match: re.Match[str]) -> str:
            nonlocal environment
            if environment is None:
                environment = os.environ if self._environment_provider is None else self._environment_provider()
            var_name: Final[str] = match["name"]
            value = environment.get(var_name)
            if not value:
                return match["var"]
            if (redacted := redact_value(var_name, value)) != value:
                self._secrets[value] = redacted
                self._secret_parts.update(self._parsed_parts(value))
            return value

        for line_number, line in lines_enum:
            # a single pass keeps a ``${NAME}`` inside a substituted value literal instead of expanding it again
            yield line_number, unprotect_env_variables(_ENV_VAR_RE.sub(expand, line))

    @staticmethod
    def _parsed_parts(value: str) -> list[str]:
        # redact() searches the parsed text: strip, shlex and repr drop or escape blanks, quotes, backslashes and
        # non-printable characters, so only the runs of the value between them survive
        return "".join(char if char.isprintable() and char not in "'\"\\" else " " for char in value).split()

    def _get_file_content(self, url: str) -> str:
        # Get the content of a file; it may be a filename, file: URL, or http: URL.
        #
        # Content is unicode. Respects ``# -*- coding:`` declarations on the retrieved files.
        #
        # :param url: file path or url
        if (scheme := get_url_scheme(url)) in {"http", "https"}:
            source = self._strip_url_credentials(url)
            request = Request(source)  # ruff:ignore[suspicious-url-open-usage]  # fixed trusted URL
            parts = urllib.parse.urlsplit(url)
            if parts.username is not None:
                # urllib does not take credentials from the URL, it would read them as part of the host and port
                credentials = f"{urllib.parse.unquote(parts.username)}:{urllib.parse.unquote(parts.password or '')}"
                request.add_unredirected_header("Authorization", f"Basic {b64encode(credentials.encode()).decode()}")
            try:
                with urlopen(request, timeout=30) as response:  # ruff:ignore[suspicious-url-open-usage]  # fixed trusted URL
                    return self._read_decode(response, source, monotonic() + _HTTP_BODY_TIMEOUT)
            except HTTPException as exc:
                msg = f"Could not open requirements file {source}: {exc}"
                raise ValueError(msg) from exc
        elif scheme == "file":
            url = url_to_path(url)
        try:
            with Path(url).open("rb") as file_handler:
                return self._read_decode(file_handler, url)
        except OSError as exc:
            msg = f"Could not open requirements file {url}: {exc}"
            raise ValueError(msg) from exc

    @staticmethod
    def _strip_url_credentials(url: str) -> str:
        parts: Final[urllib.parse.SplitResult] = urllib.parse.urlsplit(url)
        if parts.username is None and parts.password is None:
            return url
        return urllib.parse.urlunsplit(parts._replace(netloc=parts.netloc.rpartition("@")[2]))

    @staticmethod
    def _read_decode(file_handler: BufferedIOBase, source: str, deadline: float | None = None) -> str:
        if not (raw := RequirementsFile._read_bounded(file_handler, source, deadline)):
            return ""
        for bom, encoding in _BOMS:
            if raw.startswith(bom):
                return raw[len(bom) :].decode(encoding)
        for line in raw.split(b"\n", 2)[:2]:
            if line.startswith(b"#") and (match := _ENCODING_RE.search(line)):
                encoding = match[1].decode("ascii")
                try:
                    return raw.decode(encoding)
                except LookupError as exc:
                    msg = f"requirements file {source} declares unknown encoding {encoding}"
                    raise ValueError(msg) from exc
                except UnicodeDecodeError as exc:
                    msg = (
                        f"requirements file {source} declares encoding {encoding} "
                        "but its content cannot be decoded with it"
                    )
                    raise ValueError(msg) from exc
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.decode(locale.getpreferredencoding(do_setlocale=False) or sys.getdefaultencoding())

    @staticmethod
    def _read_bounded(file_handler: BufferedIOBase, source: str, deadline: float | None) -> bytes:
        chunks: Final[list[bytes]] = []
        size: int = 0
        max_bytes: Final[int] = 10 * 1024 * 1024
        while True:
            chunk = file_handler.read1(64 * 1024)
            if deadline is not None and monotonic() > deadline:
                msg = f"requirements file {source} took longer than {_HTTP_BODY_TIMEOUT} seconds to download"
                raise ValueError(msg)
            if not chunk:
                break
            size += len(chunk)
            if size > max_bytes:
                msg = f"requirements file {source} exceeds the {max_bytes} byte limit"
                raise ValueError(msg)
            chunks.append(chunk)
        return b"".join(chunks)

    def _parse_line(self, line: str) -> tuple[str, Namespace]:
        args_str, options_str = self._break_args_options(line)
        opts, unknown = self._parser.parse_known_args(self._split_options(options_str))
        if unknown:
            msg = f"unrecognized arguments: {' '.join(redact_argv(unknown))}"
            raise ValueError(msg)
        return args_str, opts

    @staticmethod
    def _break_args_options(line: str) -> tuple[str, str]:
        # Break up the line into an args and options string.
        #
        # We only want to shlex (and then optparse) the options, not the args. args can contain markers which are
        # corrupted by shlex.
        tokens = line.split(" ")
        options = tokens[:]
        args = []
        for token in tokens:
            if token.startswith("-"):  # both `-` and `--` accepted
                break
            args.append(token)
            options.pop(0)
        return " ".join(args).strip(), " ".join(options)

    @property
    def _parser(self) -> ArgumentParser:
        if self._parser_private is None:
            self._parser_private = build_parser()
            self._extend_parser(self._parser_private)
        return self._parser_private

    def _extend_parser(self, parser: ArgumentParser) -> None: ...

    @staticmethod
    def _split_options(options: str) -> list[str]:
        # pip splits with POSIX rules, which drop quotes; on Windows protect path backslashes first, as commands do
        if sys.platform == "win32":  # pragma: win32 cover
            options = StrConvert.protect_windows_path_backslashes(options)
        return shlex.split(options)

    def _resolve_include(self, filename: str, req_path: str) -> str:
        if (url := _ANY_SCHEME_RE.match(req_path)) and not _SCHEME_RE.match(req_path):
            # a path join would rewrite :// to :/ and defeat the exact-value secret mask
            msg = (
                f"unsupported URL scheme {url['scheme']} for requirements file "
                f"{redact_argv([self.redact(req_path)])[0]}"
            )
            raise ValueError(msg)
        if _SCHEME_RE.search(filename):  # original file is over http
            return urllib.parse.urljoin(filename, req_path)  # do a url join so relative paths work
        if not _SCHEME_RE.search(req_path):  # original file and nested file are paths
            return str(Path(filename).parent / req_path)  # do a join so relative paths work
        return req_path

    def redact(self, text: str) -> str:
        """Replace the secret values in a text with a placeholder.

        :param text: the text to redact

        :returns: the redacted text

        """
        secrets: Final[dict[str, str]] = self._secrets | self._req_parser._secrets  # ruff:ignore[private-member-access]  # nested files
        for value in sorted(secrets, key=len, reverse=True):  # longest first, as a value may contain another one
            text = text.replace(value, secrets[value])
        if parts := self._secret_parts | self._req_parser._secret_parts:  # ruff:ignore[private-member-access]  # nested files
            part: Final[str] = "|".join(map(re.escape, sorted(parts, key=len, reverse=True)))
            # the parsed text joins the parts of a secret, or keeps white space, quotes and repr escapes between them
            escape: Final[str] = r"\\(?:[nrt]|x[0-9a-f]{2}|u[0-9a-f]{4}|U[0-9a-f]{8})"
            run: Final[str] = rf"(?:{escape})*(?:{part})(?:(?:{escape}|[\s'\"\\\x00-\x1f\x7f-\x9f])*(?:{part}))*"
            text = re.sub(run, _mask_secret_parts, text)
        return text

    @property
    def _req_parser(self) -> RequirementsFile:
        return self

    @staticmethod
    def _extend_include_chain(req_path: str, include_chain: tuple[str, ...]) -> tuple[str, ...]:
        if (scheme := get_url_scheme(req_path)) in {"http", "https"}:
            identity = req_path
        else:
            identity = str(Path(url_to_path(req_path) if scheme == "file" else req_path).resolve())
        if identity in include_chain:
            msg = f"recursive requirements include: {redact_argv([req_path])[0]}"
            raise ValueError(msg)
        return (*include_chain, identity)

    @staticmethod
    def _handle_requirement_line(line: _ParsedLine) -> ParsedRequirement:
        # For editable requirements, we don't support per-requirement options, so just return the parsed requirement.
        # get the options that apply to requirements
        req_options: dict[str, bool | list[str]] = {}
        if line.is_editable:
            req_options["is_editable"] = line.is_editable
        if line.constraint:
            req_options["is_constraint"] = line.constraint
        if hash_values := getattr(line.opts, "hash", []):
            req_options["hash"] = hash_values
        config_settings: Final[list[str]] = getattr(line.opts, "config_settings", [])
        if config_settings:
            req_options["config_settings"] = config_settings
        return ParsedRequirement(line.requirement, req_options, line.filename, line.lineno)

    def _merge_option_line(self, base_opt: Namespace, opt: Namespace, filename: str) -> None:
        # percolate options upward
        _merge_requirement_files(base_opt, opt)
        _merge_hashes_and_features(base_opt, opt)
        _merge_index_urls(base_opt, opt)
        _merge_find_links(base_opt, opt, filename)
        if opt.prefer_binary:
            base_opt.prefer_binary = True
        for host in opt.trusted_host or []:
            if not hasattr(base_opt, "trusted_hosts"):
                base_opt.trusted_hosts = []
            if host not in base_opt.trusted_hosts:
                base_opt.trusted_hosts.append(host)
        if opt.binary_options:
            self._merge_package_sets(base_opt, opt.binary_options, ("no_binary", "only_binary"))
        if opt.release_options or opt.pre:
            self._merge_release_options(base_opt, opt)

    @staticmethod
    def _merge_package_sets(base_opt: Namespace, options: list[tuple[str, str]], pair: tuple[str, str]) -> None:
        # pip keeps one set per option across all lines, and a later value can clear names an earlier one added
        for name in pair:
            if not hasattr(base_opt, name):
                setattr(base_opt, name, set())
        sets: dict[str, set[str]] = {name: getattr(base_opt, name) for name in pair}
        for name, value in options:
            handle_binary_option(value, sets[name], sets[pair[1] if name == pair[0] else pair[0]])
        for name, names in sets.items():
            if not names:
                delattr(base_opt, name)

    @classmethod
    def _merge_release_options(cls, base_opt: Namespace, opt: Namespace) -> None:
        # Older pip versions need --pre, but newer ones reject it alongside explicit release options.
        if opt.release_options:
            if base_opt.__dict__.pop("pre", False):
                base_opt.all_releases = {":all:"}
            cls._merge_package_sets(base_opt, opt.release_options, ("all_releases", "only_final"))
        if opt.pre:
            if not (hasattr(base_opt, "all_releases") or hasattr(base_opt, "only_final")):
                base_opt.pre = True
                return
            # pip adds :all: for --pre without clearing package-specific exceptions.
            base_opt.all_releases = {":all:"}

    def _key_func(  # ruff:ignore[unused-self]  # override keeps self
        self, line: ParsedRequirement
    ) -> tuple[int, tuple[int, str, str]]:
        order: dict[type, int] = {Requirement: 0, Path: 1, str: 2}
        between = order[type(line.requirement)], str(line.requirement).lower(), str(line.options)
        if "is_constraint" in line.options:
            return 2, between
        if "is_editable" in line.options:
            return 1, between
        return 0, between

    @property
    def requirements(self) -> list[ParsedRequirement]:
        """The requirements the file declares, including those of the files it includes."""
        self._ensure_requirements_parsed()
        return cast("list[ParsedRequirement]", self._requirements)

    @property
    def as_root_args(self) -> list[str]:
        """The command line arguments the requirements are installed with, from the root file."""
        if self._as_root_args is None:
            opt = Namespace()
            result: list[str] = []
            for req in self._parse_requirements(opt=opt, recurse=False):
                result.extend(req.as_args())
            result.extend(arg for group in self._option_groups(opt) for arg in group)
            self._as_root_args = result
        return self._as_root_args

    # one dispatch over all pip option groups
    def _option_groups(self, opt: Namespace) -> Iterator[tuple[str, ...]]:  # ruff:ignore[unused-self]  # override keeps self
        for req in getattr(opt, "requirements", []):
            yield "-r", req
        for req in getattr(opt, "constraints", []):
            yield "-c", req
        yield from _index_option_groups(opt)
        for link in getattr(opt, "find_links", []):
            yield "-f", link
        if hasattr(opt, "pre"):
            yield ("--pre",)
        for host in getattr(opt, "trusted_hosts", []):
            yield "--trusted-host", host
        if hasattr(opt, "prefer_binary"):
            yield ("--prefer-binary",)
        if hasattr(opt, "require_hashes"):
            yield ("--require-hashes",)
        if hasattr(opt, "no_require_hashes"):
            yield ("--no-require-hashes",)
        for feature in getattr(opt, "features_enabled", []):
            yield "--use-feature", feature
        yield from _package_set_groups(opt, "no_binary", "only_binary")
        yield from _package_set_groups(opt, "all_releases", "only_final")


class _ParsedLine:
    def __init__(
        self,
        filename: str,
        lineno: int,
        args: str,
        opts: Namespace,
        constraint: bool,  # ruff:ignore[boolean-annotated-positional-parameter]  # keeps the signature
    ) -> None:
        self.filename = filename
        self.lineno = lineno
        self.opts = opts
        self.constraint = constraint
        if args:
            self.is_requirement = True
            self.is_editable = False
            self.requirement = args
        elif opts.editables:
            self.is_requirement = True
            self.is_editable = True
            # We don't support multiple -e on one line
            self.requirement = opts.editables[0]
        else:
            self.is_requirement = False


def unprotect_env_variables(text: str) -> str:
    """Restore the environment variable references protected with :func:`protect_env_variables`.

    :param text: the protected text

    :returns: the text with the references restored

    """
    return text.replace(f"${_ENV_LITERAL_MARK}{{", "${")


def _mask_secret_parts(match: re.Match[str]) -> str:
    # a short run inside a longer word, such as the "a" of "attrs", more likely belongs to a requirement name
    start, end = match.span()
    inside_word: Final[bool] = (start > 0 and match.string[start - 1].isalnum()) or (
        end < len(match.string) and match.string[end].isalnum()
    )
    return match[0] if inside_word and end - start < _MIN_SECRET_RUN_IN_WORD else "*" * (end - start)


class ParsedRequirement:
    """A requirement parsed from a requirements file.

    :param req: the requirement text
    :param options: the options the requirement was given with
    :param from_file: the path of the file the requirement was read from
    :param lineno: the line number the requirement was read from

    """

    def __init__(self, req: str, options: dict[str, Any], from_file: str, lineno: int) -> None:
        req = req.encode("utf-8").decode("utf-8")
        try:
            self._requirement: Requirement | Path | str = Requirement(req)
            versioned = bool(self._requirement.specifier)
        except InvalidRequirement:
            versioned = False
            if is_url(req) or any(req.startswith(f"{v}+") and is_url(req[len(v) + 1 :]) for v in VCS):
                self._requirement = req
            elif "://" in req and redact_argv([req])[0] != req:
                # Resolving a URL as a path drops a slash and defeats credential masking.
                msg = "invalid direct reference"
                raise ValueError(msg) from None
            elif _VERSION_SPECIFIER.search(req):
                versioned = True
                self._requirement = req  # invalid requirement with version specifier — let pip report the error
            else:
                self._requirement = _local_requirement(req, from_file)
        # an editable is a path by design, and a bare archive name is the user's own choice of a local file
        if versioned and not options.get("is_editable") and reads_as_path(req):
            msg = f"pip would install {req} from a local path instead of a release"
            raise ValueError(msg)
        self._options = options
        self._from_file = from_file
        self._lineno = lineno

    @override
    def __repr__(self) -> str:
        base = f"{self.__class__.__name__}(requirement={self._requirement}, "
        if self._options:
            base += f"options={self._options!r}, "
        return f"{base.rstrip(', ')})"

    @override
    def __str__(self) -> str:
        result = []
        if self.options.get("is_constraint"):
            result.append("-c")
        if self.options.get("is_editable"):
            result.append("-e")
        result.append(str(self.requirement))
        for hash_value in self.options.get("hash", []):
            result.extend(("--hash", hash_value))
        for setting in self.options.get("config_settings", []):
            result.extend(("--config-settings", setting))
        return " ".join(result)

    @property
    def options(
        self,
    ) -> dict[str, Any]:  # simplint: ignore[imprecise-annotation]  # pip options hold values of any type
        """The options the requirement was given with."""
        return self._options

    @property
    def requirement(self) -> Requirement | Path | str:
        """The requirement, as a packaging requirement."""
        return self._requirement

    @property
    def from_file(self) -> str:
        """The path of the file the requirement was read from."""
        return self._from_file

    @property
    def lineno(self) -> int:
        """The line number the requirement was read from."""
        return self._lineno

    def as_args(self) -> Iterator[str]:
        """Get the requirement as the command line arguments pip takes.

        :yields: the arguments

        """
        if self.options.get("is_editable"):
            yield "-e"
        yield str(self._requirement)


def _local_requirement(req: str, from_file: str) -> str:
    root = Path(from_file).parent.resolve()
    extras: list[str] = []
    path = root / req
    if (match := _EXTRA_PATH.fullmatch(path.name)) and path.resolve() != root:
        for extra in match["extras"].split(","):
            extra = extra.strip()  # ruff:ignore[redefined-for-or-with-target]  # loop rebinding intended
            if not extra:
                continue
            if not _EXTRA_ELEMENT.fullmatch(extra):
                extras = []
                break
            extras.append(extra)
        else:
            path = root / Path(req).parent / match["path"]
    extra_part = f"[{','.join(sorted(extras))}]" if extras else ""
    try:
        rel_path = str(path.resolve().relative_to(root))
        first, sep, _ = rel_path.partition(os.sep)
        if rel_path != "." and not (sep and _PLAIN_FOLDER.fullmatch(first)):
            rel_path = f".{os.sep}{rel_path}"
    except ValueError:
        rel_path = str(path.resolve())
    return f"{rel_path}{extra_part}"


def _merge_requirement_files(base_opt: Namespace, opt: Namespace) -> None:
    if opt.requirements:
        if not hasattr(base_opt, "requirements"):
            base_opt.requirements = []
        if opt.requirements[0] not in base_opt.requirements:
            base_opt.requirements.append(opt.requirements[0])
    if opt.constraints:
        if not hasattr(base_opt, "constraints"):
            base_opt.constraints = []
        if opt.constraints[0] not in base_opt.constraints:
            base_opt.constraints.append(opt.constraints[0])


def _merge_hashes_and_features(base_opt: Namespace, opt: Namespace) -> None:
    if opt.require_hashes:
        base_opt.require_hashes = True
    if opt.no_require_hashes:
        base_opt.no_require_hashes = True
    if opt.features_enabled:
        if not hasattr(base_opt, "features_enabled"):
            base_opt.features_enabled = []
        for feature in opt.features_enabled:
            if feature not in base_opt.features_enabled:
                base_opt.features_enabled.append(feature)
        base_opt.features_enabled.sort()


def _merge_index_urls(base_opt: Namespace, opt: Namespace) -> None:
    # pip ignores every index once --no-index is given, wherever the index options appear
    if opt.no_index is True or getattr(base_opt, "index_url", None) == []:
        base_opt.index_url = []
    elif opt.index_url:
        if getattr(base_opt, "index_url", []):
            base_opt.index_url[0] = opt.index_url
        else:
            base_opt.index_url = [opt.index_url]
    if opt.extra_index_url and getattr(base_opt, "index_url", None) != []:
        if not getattr(base_opt, "index_url", []):
            base_opt.index_url = [_DEFAULT_INDEX_URL]
        for url in opt.extra_index_url:
            if url not in base_opt.index_url:
                base_opt.index_url.append(url)


def _merge_find_links(base_opt: Namespace, opt: Namespace, filename: str) -> None:
    if opt.find_links:
        # relative to a requirements file.
        if not hasattr(base_opt, "find_links"):
            base_opt.find_links = []
        value = opt.find_links[0]
        relative_to_reqs_file = Path(filename).absolute().parent / value
        if os.path.exists(str(relative_to_reqs_file)):  # ruff:ignore[os-path-exists] # Path.exists fails on win32 <=3.7 with URI
            value = str(relative_to_reqs_file)
        if value not in base_opt.find_links:
            base_opt.find_links.append(value)


def _index_option_groups(opt: Namespace) -> Iterator[tuple[str, ...]]:
    if (index_url := getattr(opt, "index_url", None)) is not None:
        if index_url:
            if index_url[0] != _DEFAULT_INDEX_URL:
                yield "-i", index_url[0]
            for url in index_url[1:]:
                yield "--extra-index-url", url
        else:
            yield ("--no-index",)


def _package_set_groups(opt: Namespace, first: str, second: str) -> Iterator[tuple[str, ...]]:
    left: set[str] = getattr(opt, first, set())
    right: set[str] = getattr(opt, second, set())
    # --pre can shadow a final-only default until a later --all-releases :none: restores it.
    if ":all:" in left:
        right = right.difference({":all:"})
    # pip drops earlier exceptions when it sees :all:, so emit the default first.
    groups = ((first, left), (second, right))
    for name, names in reversed(groups) if ":all:" in right else groups:
        if names:
            yield f"--{name.replace('_', '-')}", ",".join(sorted(names))


def spans_lines(text: str) -> bool:
    """Check whether pip would read a text as more than one line of a requirements file.

    :param text: the text of a single requirement file line

    :returns: whether the text holds a line break or ends in a backslash

    """
    # pip splits the file with str.splitlines() and joins a line ending in a backslash with the next one
    return text != "".join(text.splitlines()) or text.endswith("\\")


class EnvironmentProvider(Protocol):
    """Callable that provides the environment variables that requirements can expand."""

    def __call__(self) -> Mapping[str, str]:
        """Get the environment variables.

        :returns: the environment variables by name

        """
        ...


def protect_env_variables(text: str) -> str:
    """Protect the environment variable references of a text from being expanded.

    :param text: the text to protect

    :returns: the protected text

    """
    return text.replace("${", f"${_ENV_LITERAL_MARK}{{")


# Defer pip-style expansion of host values until the inline parser finishes.
_ENV_LITERAL_MARK: Final[str] = "\x00"


__all__ = [
    "EnvironmentProvider",
    "ParsedRequirement",
    "ReqFileLines",
    "RequirementsFile",
    "protect_env_variables",
    "spans_lines",
    "unprotect_env_variables",
]
