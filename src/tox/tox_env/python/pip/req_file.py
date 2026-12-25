from __future__ import annotations

__lazy_modules__ = [
    "argparse",
    "packaging.utils",
    "shlex",
    "tox.config.loader.replacer",
    "tox.util.redact",
]

import re
import shlex
import sys
from argparse import Namespace
from typing import TYPE_CHECKING, Final, cast

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from tox.config.loader.replacer import HostText
from tox.util.redact import redact_argv
from tox.util.typing_compat import override

from .req.file import (
    ParsedRequirement,
    ReqFileLines,
    RequirementsFile,
    protect_env_variables,
    spans_lines,
    unprotect_env_variables,
)

_OPTION_END: Final[re.Pattern[str]] = re.compile(
    r"""
    (?<! [\\\s] )  # Only start at the first unescaped space to avoid rescanning long runs.
    \s+
    (?= [#-] )    # Leave comments and subsequent options for the requirements parser.
    """,
    re.VERBOSE,
)
_UNESCAPED_SPACE_RE: Final[re.Pattern[str]] = re.compile(
    r"""
    (?<! \\ )   # not preceded by backslash
    ( \s )      # capture whitespace
    """,
    re.VERBOSE,
)

if TYPE_CHECKING:
    from argparse import ArgumentParser
    from collections.abc import Iterator
    from pathlib import Path
    from typing import ClassVar, Self

    from packaging.utils import NormalizedName
    from typing_extensions import TypeIs

    from .req.file import EnvironmentProvider


_ENV_VAR_PATTERN: Final[re.Pattern[str]] = re.compile(r"\$\{[A-Z0-9_]+\}")

_PARTS_PATTERN: Final[re.Pattern[str]] = re.compile(r"\x00\d+\x00")

_ESCAPE_PATTERN: Final[re.Pattern[str]] = re.compile(r"""[\s\\'"]""")


class _PythonRequirementsFile(RequirementsFile):
    _CONSTRAINT: ClassVar[bool]
    _FIELD: ClassVar[str]

    def __init__(
        self,
        raw: str | list[str] | list[Requirement],
        root: Path,
        environment_provider: EnvironmentProvider | None = None,
    ) -> None:
        super().__init__(root / "tox.ini", constraint=self._CONSTRAINT, environment_provider=environment_provider)
        if isinstance(raw, list):
            lines = []
            for item in raw:
                line = item.for_pip if isinstance(item, _ProvisionRequirement) else str(item)
                if isinstance(item, Requirement) and spans_lines(line):
                    msg = "a requirement entry cannot contain a line break or end in a backslash"
                    raise ValueError(msg)
                lines.append(line)
            raw = "\n".join(lines)
        self._raw = self._normalize_raw(raw)
        self._unroll: tuple[list[str], list[str]] | None = None
        self._req_parser_: RequirementsFile | None = None

    @classmethod
    def _normalize_raw(cls, raw: str) -> str:
        # a line ending in an unescaped \ is treated as a line continuation and the newline following it is effectively
        # ignored
        raw = "".join(raw.replace("\r", "").split("\\\n"))
        # for tox<4 supporting requirement/constraint files via -rreq.txt/-creq.txt
        lines: list[str] = [cls._normalize_line(line) for line in raw.splitlines()]
        adjusted = "\n".join(cls._adjust_lines(lines))
        return f"{adjusted}\n" if raw.endswith("\\\n") else adjusted

    @classmethod
    def _normalize_line(cls, line: str) -> str:
        arg_match = next(
            (
                arg
                for arg in ONE_ARG
                if line.startswith(arg)
                and len(line) > len(arg)
                and not (line[len(arg)].isspace() or line[len(arg)] == "=")
            ),
            None,
        )
        if arg_match is not None:
            line = f"{arg_match} {line[len(arg_match) :]}"
        option, separator, value = line.partition("=")
        if separator and option in _ONE_ARG_ESCAPE:
            # The requirements reader splits -rfile after -r, leaving a leading equals sign in the filename.
            prefix = "-r " if option == "-r" else f"{option}="
            if value[:1] in {"'", '"'}:
                return f"{prefix}{value}"
            boundary = _OPTION_END.search(value)
            end = boundary.start() if boundary else len(value)
            operand = value[:end]
            if _UNESCAPED_SPACE_RE.search(operand):
                # On Windows a backslash before a space can end a directory name.
                if sys.platform != "win32":
                    operand = operand.replace(r"\ ", " ")
                operand = shlex.quote(operand)
            return f"{prefix}{operand}{value[end:]}"
        escape_match = next(
            (e for e in _ONE_ARG_ESCAPE if line.startswith(e) and len(line) > len(e) and line[len(e)].isspace()), None
        )
        # a quoted value already keeps its spaces, escaping inside the quotes would add literal backslashes
        if escape_match is not None and (value := line[len(escape_match) + 1 :]).lstrip()[:1] not in {"'", '"'}:
            escaped = _UNESCAPED_SPACE_RE.sub(r"\\\1", value)
            line = f"{line[: len(escape_match)]} {escaped}"
        return line

    @classmethod
    def _adjust_lines(cls, lines: list[str]) -> list[str]:
        return lines

    @classmethod
    def factory(
        cls,
        root: Path,
        raw: object,  # simplint: ignore[imprecise-annotation]  # raw requirement values can be of any type
        environment_provider: EnvironmentProvider | None = None,
    ) -> Self:
        """Create the requirements file that matches the setting, from its value.

        :param root: the directory the relative paths of the file are resolved against
        :param raw: the value of the setting
        :param environment_provider: the provider of the environment variables the file can expand

        :returns: the requirements file

        :raises TypeError: when the value is neither a string nor a list of strings or requirements

        """
        if not cls._valid_raw(raw):
            raise TypeError(_factory_type_error(cls._FIELD, raw))
        return cls(raw, root, environment_provider)

    @staticmethod
    def _valid_raw(raw: object) -> TypeIs[str | list[str] | list[Requirement]]:
        return isinstance(raw, str) or (
            isinstance(raw, list)
            and (all(isinstance(item, str) for item in raw) or all(isinstance(item, Requirement) for item in raw))
        )

    @property
    @override
    def _req_parser(self) -> RequirementsFile:
        if self._req_parser_ is None:
            self._req_parser_ = RequirementsFile(
                path=self._path, constraint=self._CONSTRAINT, environment_provider=self._environment_provider
            )
        return self._req_parser_

    @override
    def _get_file_content(self, url: str) -> str:
        return self._raw  # only the file itself is read here, nested files go through the plain parser

    @override
    def _pre_process(self, content: str) -> ReqFileLines:
        for at, line in super()._pre_process(content):
            if line.startswith("-r") or (line.startswith("-c") and line[2:3].isalpha()):
                found_line = f"{line[0:2]} {line[2:]}"
            else:
                found_line = line
            yield at, found_line

    @override
    def _expand_env_variables(self, lines_enum: ReqFileLines) -> ReqFileLines:
        for line_number, line in lines_enum:
            yield line_number, self._expand_env_line(line_number, line)

    def _expand_env_line(self, line_number: int, line: str) -> str:
        expanded: Final[str] = next(super()._expand_env_variables(iter(((line_number, line),))))[1]
        env_var_pattern: Final[re.Pattern[str]] = _ENV_VAR_PATTERN
        if not env_var_pattern.fullmatch(line):
            marked: Final[str] = unprotect_env_variables(
                env_var_pattern.sub(lambda match: f"\x00{match.start()}\x00", line)
            )
            self.validate_requirement_options(marked, expanded, preprocessed=True)
        return expanded

    @classmethod
    def validate_requirement_options(cls, source: str, expanded: str, *, preprocessed: bool = False) -> None:
        """Check that the options of a requirement line are allowed in this setting.

        :param source: the source of the setting
        :param expanded: the requirement line, expanded
        :param preprocessed: whether the line was already preprocessed

        :raises ValueError: when the line uses an option that is not allowed

        """
        error_message: Final[str] = "a requirement substitution cannot change pip options"
        source_lines: Final[list[list[str]]] = cls._requirement_tokens(source, preprocessed=preprocessed)
        expanded_lines: Final[list[list[str]]] = cls._requirement_tokens(expanded, preprocessed=preprocessed)
        if len(source_lines) != len(expanded_lines):
            raise ValueError(error_message)
        for source_tokens, expanded_tokens in zip(source_lines, expanded_lines, strict=True):
            if len(source_tokens) != len(expanded_tokens) or any(
                not cls._same_requirement_token(before, after)
                for before, after in zip(source_tokens, expanded_tokens, strict=True)
            ):
                raise ValueError(error_message)

    @classmethod
    def _requirement_tokens(cls, raw: str, *, preprocessed: bool) -> list[list[str]]:
        lines: ReqFileLines = enumerate(raw.splitlines(), start=1)
        if not preprocessed:
            lines = cls._ignore_comments(cls._join_lines(enumerate(cls._normalize_raw(raw).splitlines(), start=1)))
        result: Final[list[list[str]]] = []
        for _, line in lines:
            args, options = cls._break_args_options(line)
            result.append([args, *cls._split_options(options)])
        return result

    @staticmethod
    def _same_requirement_token(source: str, expanded: str) -> bool:
        parts: Final[list[str]] = _PARTS_PATTERN.split(source)
        if len(parts) == 1:
            return source == expanded
        return re.fullmatch(".*?".join(re.escape(part) for part in parts), expanded, flags=re.DOTALL) is not None

    def lines(self, *, preserve_host_values: bool = False, for_command: bool = False) -> list[str]:
        # as_root_args raises what tox run would raise, and when pip gets no arguments there is nothing to show
        """Get the requirement lines of the file.

        :param preserve_host_values: whether to return the original lines with protected host values for another parser
        :param for_command: whether the lines become command text, where each requirement has to stay one argument

        :returns: the lines

        """
        if not self.as_root_args:
            return []
        if preserve_host_values:
            return self._raw.splitlines()
        # pip merges global options across lines, so they render from the merged state through the install-argument
        # renderer, at the first option line, while requirements, comments and -r/-c/-e lines stay as written.
        lines: list[str] = []
        merged, at = Namespace(), None
        for line in unprotect_env_variables(self._raw).splitlines():
            if (opts := self._global_options(line)) is None:
                lines.extend(self._command_line(line) if for_command else [line])
            else:
                at = len(lines) if at is None else at
                self._merge_option_line(merged, opts, str(self._path))
        if at is not None:
            lines[at:at] = [" ".join(self._escape(arg) for arg in group) for group in self._option_groups(merged)]
        return lines

    def _global_options(self, line: str) -> Namespace | None:
        for _, content in self._ignore_comments(enumerate([line])):
            args, opts = self._parse_line(content)
            if not (args or opts.editables or opts.requirements or opts.constraints):
                return opts
        return None

    def _command_line(self, line: str) -> Iterator[str]:
        # pip splits only a line's options and drops its comment, but a command splits all its text, so escape the
        # requirement to keep it one argument
        for _, content in self._ignore_comments(enumerate([line])):
            requirement, options = self._break_args_options(content)
            yield " ".join(part for part in (requirement and self._escape(requirement), options) if part)

    @staticmethod
    def _escape(arg: str) -> str:
        # The rendered option must keep its argument boundary when parsed again. On Windows a backslash is a path
        # separator, so quote instead of escaping.
        if sys.platform == "win32":  # pragma: win32 cover
            return shlex.quote(arg)
        return _ESCAPE_PATTERN.sub(r"\\\g<0>", arg) or "''"

    @override
    def _parse_requirements(self, opt: Namespace, recurse: bool) -> list[ParsedRequirement]:
        # requirements recursively included from other files are not checked
        requirements = super()._parse_requirements(opt, recurse)
        for req in requirements:
            if req.from_file == str(self.path):
                self._validate_requirement(req)
        return requirements

    def _validate_requirement(self, req: ParsedRequirement) -> None:
        raise NotImplementedError

    def unroll(self) -> tuple[list[str], list[str]]:
        """Split the requirement lines into the requirements, and the options of the file.

        :returns: the requirement lines and the option lines

        :raises ValueError: when a line uses an option that is not allowed in this setting

        """
        if self._unroll is None:
            opts_dict = self.options.__dict__
            if not self.requirements and opts_dict:
                msg = "no dependencies"
                raise ValueError(msg)
            self._unroll = (
                [self.redact(opt) for opt in _render_options(opts_dict)],
                [self.redact(str(req)) for req in self.requirements],
            )
        return self._unroll


class _ProvisionRequirement(Requirement):
    def __init__(self, value: str, protected: str) -> None:
        super().__init__(value)
        # Packaging parses the plain marker for config consumers. Only the installer reads the protected spelling.
        self.for_pip = protected


def _factory_type_error(
    field: str,
    raw: object,  # simplint: ignore[imprecise-annotation]  # raw requirement values can be of any type
) -> str:
    expected = "str, list[str], or list[Requirement]"
    if isinstance(raw, list):
        bad_items = ", ".join(
            f"[{i}] {type(item).__name__}" for i, item in enumerate(raw) if not isinstance(item, (str, Requirement))
        )
        return f"{field} expected {expected}, got list with invalid items: {bad_items}"
    return f"{field} expected {expected}, got {type(raw).__name__}: {raw!r}"


def _render_options(options: dict[str, bool | str | list[str]]) -> list[str]:
    # set-valued options (e.g. no_binary) render sorted so the value is stable across hash seeds - the install
    # cache compares these strings and an order change would force a spurious recreate
    return [
        f"{key}={','.join(sorted(cast('set[str]', value))) if isinstance(value, set) else value}"
        for key, value in options.items()
    ]


class PythonDeps(_PythonRequirementsFile):
    """The dependencies of a tox environment, as set by its ``deps`` setting."""

    _CONSTRAINT = False
    _FIELD = "deps"

    def __add__(self, other: _PythonRequirementsFile) -> Self:
        # a new instance, so nothing parsed from the earlier text outlives it
        return type(self)(f"{self._raw}\n{other._raw}", self._path.parent, self._environment_provider)

    @staticmethod
    def provision_requirement(
        value: object,  # simplint: ignore[imprecise-annotation]  # factories also receive in-memory values
    ) -> Requirement:
        """Parse a provisioning requirement while retaining substitutions for the installer.

        :param value: the requirement from the project configuration

        :returns: the requirement used to check the hosting environment

        :raises TypeError: if the configuration entry is not a string

        """
        if not isinstance(value, str):
            msg = f"requires entries must be strings, got {type(value).__name__}"
            raise TypeError(msg)
        if isinstance(value, HostText) and (protected := value.protect(protect_env_variables)) != value:
            return _ProvisionRequirement(value, protected)
        return Requirement(value)

    def force(self, forced: dict[NormalizedName, Requirement]) -> set[NormalizedName]:
        """Replace the listed requirements pip installs with the forced ones that have the same name.

        :param forced: the forced requirements by normalized name

        :returns: the names that were replaced

        """
        replaced: set[NormalizedName] = set()
        for at, entry in enumerate(self.as_root_args):
            # plain requirements sort first; after them come editables, options and option values that can read as names
            if entry.startswith("-"):
                break
            try:
                req = Requirement(entry)
            except InvalidRequirement:
                continue
            if (name := canonicalize_name(req.name)) in forced:
                self.as_root_args[at] = str(forced[name])
                replaced.add(name)
        return replaced

    @override
    def _extend_parser(self, parser: ArgumentParser) -> None:
        parser.add_argument("--no-deps", action="store_true", dest="no_deps", default=False)

    @override
    def _merge_option_line(self, base_opt: Namespace, opt: Namespace, filename: str) -> None:
        super()._merge_option_line(base_opt, opt, filename)
        if getattr(opt, "no_deps", False):  # if the option comes from a requirements file this flag is missing there
            base_opt.no_deps = True

    @override
    def _option_groups(self, opt: Namespace) -> Iterator[tuple[str, ...]]:
        yield from super()._option_groups(opt)
        if getattr(opt, "no_deps", False):
            yield ("--no-deps",)

    @override
    def _validate_requirement(self, req: ParsedRequirement) -> None:
        # Per-requirement options belong in a requirements file, not a deps entry.
        for illegal_option in ("hash", "config_settings"):
            if req.options.get(illegal_option):
                option: str = illegal_option.replace("_", "-")
                entry = redact_argv([self.redact(str(req))])[0]
                msg = f"Cannot use --{option} in deps list, it must be in requirements file. ({entry})"
                raise ValueError(msg)


class PythonConstraints(_PythonRequirementsFile):
    """The constraints of a tox environment, as set by its ``constraints`` setting."""

    _CONSTRAINT = True
    _FIELD = "constraints"

    def __add__(self, other: _PythonRequirementsFile) -> Self:
        # the text holds each entry behind -c, which a constraints entry cannot start with, so join the bare entries
        lines: Final[list[str]] = [*self._raw.splitlines(), *other._raw.splitlines()]
        return type(self)(
            "\n".join(line.removeprefix("-c ") for line in lines), self._path.parent, self._environment_provider
        )

    @classmethod
    @override
    def _adjust_lines(cls, lines: list[str]) -> list[str]:
        if any(line.startswith("-") for line in lines):
            msg = "only constraints files or URLs can be provided"
            raise ValueError(msg)
        return [f"-c {line}" if any(cls._ignore_comments(enumerate([line]))) else line for line in lines]

    @classmethod
    @override
    def _requirement_tokens(cls, raw: str, *, preprocessed: bool) -> list[list[str]]:
        if not preprocessed:
            # pip reads each entry behind -c, where quotes and tabs split it too; skip _adjust_lines, as a substituted
            # fragment may start with a dash
            lines: Final[ReqFileLines] = cls._ignore_comments(cls._join_lines(enumerate(raw.splitlines(), start=1)))
            raw = "\n".join(f"-c {line}" for _, line in lines)
        return super()._requirement_tokens(raw, preprocessed=True)

    @override
    def lines(self, *, preserve_host_values: bool = False, for_command: bool = False) -> list[str]:
        # _adjust_lines prefixes each entry with -c for the parser, while the setting holds the bare file or URL
        lines: Final[list[str]] = super().lines(preserve_host_values=preserve_host_values, for_command=for_command)
        return [line.removeprefix("-c ") for line in lines]

    @override
    def _validate_requirement(self, req: ParsedRequirement) -> None:
        if req.options:
            entry = redact_argv([self.redact(str(req))])[0]
            msg = f"Cannot provide options in constraints list, only paths or URL can be provided. ({entry})"
            raise ValueError(msg)


_ONE_ARG_ESCAPE: Final[frozenset[str]] = frozenset({
    "-c",
    "--constraint",
    "-r",
    "--requirement",
    "-f",
    "--find-links",
    "-e",
    "--editable",
})
ONE_ARG: Final[frozenset[str]] = frozenset({
    "-i",
    "--index-url",
    "--extra-index-url",
    "-e",
    "--editable",
    "-c",
    "--constraint",
    "-r",
    "--requirement",
    "-f",
    "--find-links",
    "--trusted-host",
    "--use-feature",
    "--no-binary",
    "--only-binary",
})
"""The options of a requirement file that take one argument."""


__all__ = [
    "ONE_ARG",
    "PythonConstraints",
    "PythonDeps",
]
