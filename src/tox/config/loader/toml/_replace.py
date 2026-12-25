from __future__ import annotations

__lazy_modules__ = [
    "ast",
    "copy",
    "glob",
    "pathlib",
    "tox.config.loader.api",
    "tox.config.loader.ini.factor",
    "tox.config.loader.str_convert",
    "tox.config.loader.stringify",
    "tox.config.set_env",
    "tox.config.sets",
    "tox.config.types",
    "tox.tox_env.python.pip.req.file",
    "tox.tox_env.python.pip.req_file",
    f"{__spec__.parent}._validate",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

import ast
import glob
import os
import re
from copy import copy
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol, cast

from tox.config.loader.api import apply_overrides_to_raw
from tox.config.loader.ini.factor import active_factors
from tox.config.loader.replacer import (
    Arguments,
    ConfigDefault,
    HostText,
    MatchError,
    MatchExpression,
    MatchRecursionError,
    RawText,
    ReplaceReference,
    RequirementLineCallbacks,
    find_replace_expr,
    load_posargs,
    replace,
    replace_env,
    replace_program,
    replace_requirement_lines,
)
from tox.config.loader.str_convert import StrConvert
from tox.config.loader.stringify import stringify, stringify_install_command, stringify_reference
from tox.config.set_env import SetEnvReference
from tox.config.sets import EnvConfigSet
from tox.config.types import Command, EnvList, InstallLiteral, InstallPlaceholder
from tox.tox_env.python.pip.req.file import protect_env_variables, spans_lines
from tox.tox_env.python.pip.req_file import PythonConstraints, PythonDeps
from tox.util.typing_compat import override

from ._validate import validate

if TYPE_CHECKING:
    from collections.abc import Iterator

    from tox.config.loader.api import ConfigLoadArgs, Override
    from tox.config.loader.replacer import MatchArg
    from tox.config.main import Config
    from tox.config.sets import ConfigSet
    from tox.config.source.toml_pyproject import TomlSection

    from . import TomlLoader
    from ._api import TomlTypes


class _Directive(Protocol):
    def __call__(self, value: dict[str, TomlTypes], depth: int, /, *, skip_str: bool) -> TomlTypes: ...


class Unroll:
    """Expand the replacement tokens in a TOML value against the configuration it is loaded for.

    :param conf: the configuration the replacements read from
    :param loader: the loader the value was read by
    :param args: the arguments of the configuration load
    :param program_depth: the nesting depth at which the first program word sits, if any
    :param requirement_type: the setting type of the requirement entries the value holds, ``None`` when it holds none

    :var factors: the factors active for the environment being loaded
    :var install_template: whether the value is an install command template, whose authored ``{opts}`` and
        ``{packages}`` arguments are slots

    """  # simplint: ignore[function-docstring]  # existing public docs

    def __init__(
        self,
        conf: Config | None,
        loader: TomlLoader,
        args: ConfigLoadArgs,
        *,
        program_depth: int | None,
        requirement_type: type[PythonDeps | PythonConstraints] | None,
    ) -> None:
        self.conf = conf
        self.loader = loader
        self.args = args
        # Spreads can move the first program word through nested lists.
        self._program_depth = program_depth
        self.requirement_type = requirement_type
        self.install_template = False
        self._refs: list[str] = []
        self.factors = active_factors(args.env_name)

    def __call__(self, value: TomlTypes, depth: int = 0, *, skip_str: bool = False) -> TomlTypes:
        # Replace all active tokens within value according to the config.
        depth += 1
        MatchRecursionError.check(depth, value)
        if isinstance(value, SetEnvReference):
            return value
        if isinstance(value, str):
            if not skip_str and self.conf is not None:  # core config does not support string substitution
                reference: Final[TomlReplaceLoader] = TomlReplaceLoader(self.conf, self.loader)
                if self.requirement_type is not None:
                    value = replace_requirement_lines(
                        self.conf,
                        reference,
                        value,
                        self.args,
                        callbacks=RequirementLineCallbacks(
                            validate_options=self.requirement_type.validate_requirement_options,
                            protect_host_value=protect_env_variables,
                        ),
                    )
                elif self._program_depth is not None:
                    value = replace_program(self.conf, reference, value, self.args)
                else:
                    value = replace(self.conf, reference, value, self.args)
            return value
        if isinstance(value, list):
            return self._replace_list(value, depth, skip_str=skip_str)
        if isinstance(value, dict):
            return self._replace_dict(value, depth, skip_str=skip_str)
        return value  # int, float or bool: no reference or substitution possible

    def _replace_list(self, value: list[TomlTypes], depth: int, *, skip_str: bool) -> TomlTypes:
        res_list: Final[list[TomlTypes]] = []
        for val in value:
            got = self._replace_entry(val, depth, res_list, skip_str=skip_str)
            if isinstance(got, SetEnvReference):
                if got.shape != ("array" if (isinstance(val, dict) and bool(val.get("extend"))) else "table"):
                    msg = "set_env arrays require table references or array references with extend=true"
                    raise TypeError(msg)
                res_list.append(got)
            elif not (isinstance(val, dict) and val.get("replace") and val.get("extend")):
                res_list.append(got)
            elif val.get("marker"):
                # A marked result is a table; extending it would add its keys as list entries.
                msg = "a replace with extend=true cannot have a marker"
                raise MatchError(msg)
            elif isinstance(got, str):
                # ``extend`` spreads an iterable result (list, set of extras, ...) into the
                # parent. A scalar string is the exception: iterating it would split it
                # character by character, so a non-empty one is appended as a single item while
                # an empty one (a false ``if`` with no ``else``, yielding "") contributes nothing.
                if got:
                    res_list.append(cast("TomlTypes", got))
            else:
                res_list.extend(cast("list[Any]", got))
        return res_list

    def _replace_entry(self, entry: TomlTypes, depth: int, before: list[TomlTypes], *, skip_str: bool) -> TomlTypes:
        if self.install_template and type(entry) is str and entry in InstallPlaceholder.VALUES:
            entry = InstallPlaceholder(entry)
        program_depth = self._program_depth
        self._program_depth = self._entry_program_depth(program_depth, entry, before)
        try:
            return self(entry, depth, skip_str=skip_str)
        finally:
            self._program_depth = program_depth

    @staticmethod
    def _entry_program_depth(depth: int | None, entry: TomlTypes, before: list[TomlTypes]) -> int | None:
        if depth == 1 and before not in ([], ["-"], ["!"]):
            return None
        if depth and not (isinstance(entry, dict) and entry.get("replace") and entry.get("extend")):
            return depth - 1
        return depth

    def _replace_dict(self, value: dict[str, TomlTypes], depth: int, *, skip_str: bool) -> TomlTypes:
        replace_type = value.get("replace")
        if (directive := self._directive(replace_type)) is None:
            # need to inspect every entry of the table to check for reference.
            return {key: self(val, depth, skip_str=skip_str) for key, val in value.items()}
        marker = value.get("marker")
        result = directive(value, depth, skip_str=skip_str)
        return {"value": result, "marker": marker} if marker else result

    def _directive(self, replace_type: TomlTypes) -> _Directive | None:
        if replace_type == "posargs" and self.conf is not None:
            return self._replace_posargs
        if replace_type == "env":
            return self._replace_env
        if replace_type == "glob":
            return self._replace_glob
        if replace_type == "if":
            return self._replace_if
        if replace_type == "ref":
            return self._replace_ref
        return None

    def _replace_posargs(self, value: dict[str, TomlTypes], depth: int, *, skip_str: bool) -> TomlTypes:
        got_posargs = load_posargs(cast("Config", self.conf), self.args, program_first=self._program_depth == 1)
        if got_posargs is None:
            return [self(v, depth, skip_str=skip_str) for v in cast("list[str]", value.get("default", []))]
        if validate(value.get("substitute", False), bool):
            return [self(arg, depth, skip_str=skip_str) for arg in got_posargs]
        if self.requirement_type is not None:
            return [protect_env_variables(arg) for arg in got_posargs]
        return [*got_posargs]

    def _replace_env(self, value: dict[str, TomlTypes], depth: int, *, skip_str: bool) -> TomlTypes:
        name = validate(value["name"], str)
        default = self(value.get("default", ""), depth, skip_str=skip_str)
        if skip_str:  # set_env resolves it when read, seeing the keys next to it
            # a parsed expression keeps the default verbatim, which the {env:NAME:DEFAULT} text cannot always do
            return MatchExpression([["env"], [name], _parse_arg(default)])
        # use a copy of the chain so this substitution's env references do not leak into
        # adjacent entries of the same value tree and spuriously trip the circular check (#2869)
        result: Final[str] = replace_env(self.conf, [name, validate(default, str)], self.args.copy())
        if self.requirement_type is not None and isinstance(result, HostText):
            return result.protect(protect_env_variables)
        return result

    def _replace_glob(self, value: dict[str, TomlTypes], depth: int, *, skip_str: bool) -> TomlTypes:
        # substitute the pattern and the fallback like the INI ``{glob:PATTERN:DEFAULT}`` form does
        resolved: dict[str, TomlTypes] = {}
        if "pattern" in value:
            pattern_unroll = copy(self)
            pattern_unroll.args = self.args.copy(glob_pattern=True)
            resolved["pattern"] = pattern_unroll(value["pattern"], depth, skip_str=skip_str)
        if "default" in value:
            resolved["default"] = self(value["default"], depth, skip_str=skip_str)
        if skip_str:  # set_env resolves it when read, seeing the keys next to it
            return MatchExpression([["glob"], *(_parse_arg(resolved.get(key, "")) for key in ("pattern", "default"))])
        result: Final[list[TomlTypes] | str] = _replace_glob_toml(
            self.conf, {**value, **resolved}, requirement=self.requirement_type is not None
        )
        if self.requirement_type is not None:
            for entry in result if isinstance(result, list) else [result]:
                if isinstance(entry, str) and spans_lines(entry):
                    msg = "a globbed requirement path cannot contain a line break or end in a backslash"
                    raise ValueError(msg)
        return result

    def _replace_if(self, value: dict[str, TomlTypes], depth: int, *, skip_str: bool) -> TomlTypes:
        return _replace_if_toml(value, self, depth, self.factors, skip_str=skip_str)

    def _replace_ref(self, value: dict[str, TomlTypes], depth: int, *, skip_str: bool = False) -> TomlTypes:
        if self.conf is not None and (env := value.get("env")) and (key := value.get("key")):
            source = self.conf.get_env(cast("str", env), package=None)
            if key in {"set_env", "setenv"}:
                # the loaded set_env holds resolved values and tox's variables for its own environment, so sharing it
                # would let an include re-parse a resolved value as new lines
                return cast("TomlTypes", source.configured_set_env(self.args.chain))
            if skip_str:
                if (name := validate(key, str)) not in source:
                    raise KeyError(name)
                # set_env substitutes a value when it reads it, so a resolved value would be substituted a second time
                # and an include would split it into lines; the string reference resolves once and keeps it as data
                section = cast("TomlSection", self.loader.section)
                env_table = section.test_env(_REFERENCE_SPECIAL.sub(r"\\\g<0>", validate(env, str))).key
                return f"{{[{env_table}]{name}}}"
            # the referenced value arrives converted for its own key, return it in the raw shape a TOML key parses
            referenced = self._env_value(source, cast("str", key))
            if (
                self.requirement_type is not None
                and isinstance(text := stringify_reference(referenced, constant=False), Arguments)
                and text.entry_has_line_break
            ):
                msg = "a substitution within a requirement cannot add a line break"
                raise ValueError(msg)
            if self.args.glob_pattern and isinstance(referenced, Path):
                return glob.escape(str(referenced))
            if self.requirement_type is not None and isinstance(referenced, (str, Path)):
                referenced = protect_env_variables(str(referenced))
            return self._to_raw(referenced)
        if of := value.get("of"):
            return self._replace_ref_of(validate(of, list[str]), depth, skip_str=skip_str)
        return value

    def _env_value(
        self, source: EnvConfigSet, key: str
    ) -> object:  # simplint: ignore[imprecise-annotation]  # settings have no single type
        if self.install_template and key == "install_command":  # keep the slots for this environment to fill
            template: Final[Command] = source.configured_install_command(self.args.chain)
            if isinstance(template, Command):
                return template
        return source[key]

    @staticmethod
    def _to_raw(value: object) -> TomlTypes:  # simplint: ignore[imprecise-annotation]  # TOML values can have any shape
        if isinstance(value, (PythonDeps, PythonConstraints)):
            value = value.lines(preserve_host_values=True)
        elif isinstance(value, Command):
            value = value.raw_args
        elif isinstance(value, list) and all(isinstance(entry, Command) for entry in value):
            value = [entry.raw_args for entry in value]
        elif isinstance(value, Path):
            value = str(value)
        elif isinstance(value, EnvList):
            value = list(value.envs)
        elif isinstance(value, set):  # sort it like stringify does, so the order is stable
            value = sorted(value)
        return cast("TomlTypes", value)

    def _replace_ref_of(self, of: list[str], depth: int, *, skip_str: bool) -> TomlTypes:
        if (path := self.loader.section.SEP.join(of)) in self._refs:
            msg = f"circular reference {' -> '.join([*self._refs, path])}"
            raise MatchRecursionError(msg)
        loaded: TomlTypes = self.loader.load_raw_from_root(path)
        if self.conf is not None:
            *namespace_parts, ref_key = of
            namespace = self.loader.section.SEP.join(namespace_parts)
            keys = {"set_env", "setenv"} if ref_key in {"set_env", "setenv"} else {ref_key}
            overrides = [entry for entry in self.conf.overrides.get(namespace, []) if entry.key in keys]
            if skip_str and ref_key in {"set_env", "setenv"} and overrides:
                args = self.args.copy()
                args.chain.append(path)
                loaded = self.loader.set_env_reference(loaded, overrides, self.conf, args)
            # only a list of commands puts its program word below two lists: the command list, then its arguments
            elif overrides and (self._program_depth or 0) > 1:
                return self._override_commands(self.conf, path, loaded, overrides, depth)
            else:
                loaded = apply_overrides_to_raw(overrides, ref_key, loaded)
        return self._resolve_ref(path, loaded, depth, skip_str=skip_str)

    def _override_commands(
        self, conf: Config, path: str, loaded: TomlTypes, overrides: list[Override], depth: int
    ) -> list[TomlTypes]:
        # substitute before splitting, as a direct override does, so a multi-word {posargs} gives several arguments
        last_replace = max((index for index, entry in enumerate(overrides) if not entry.append), default=None)
        commands: list[TomlTypes] = (
            validate(self._resolve_ref(path, loaded, depth, skip_str=False), list) if last_replace is None else []
        )
        for entry in overrides[last_replace or 0 :]:
            lines = self.loader.substitute(entry.value, conf, self.args, of_type=list[Command])
            commands.extend(validate(self._to_raw(StrConvert().to(lines, list[Command], None)), list))
        return commands

    def _resolve_ref(self, path: str, loaded: TomlTypes, depth: int, *, skip_str: bool) -> TomlTypes:
        self._refs.append(path)
        try:
            return self(loaded, depth, skip_str=skip_str)
        finally:
            self._refs.pop()


class TomlReplaceLoader(ReplaceReference):
    """Resolve the references in a string taken from a TOML document.

    :param conf: the configuration the references read from
    :param loader: the loader the string was read by
    :param command: whether the string is a whole command line, where a referenced install command keeps its slots

    """  # simplint: ignore[function-docstring]  # existing public docs

    def __init__(self, conf: Config, loader: TomlLoader, *, command: bool = False) -> None:
        self.conf = conf
        self.loader = loader
        self.command = command

    @override
    def __call__(self, value: str, conf_args: ConfigLoadArgs) -> str | ConfigDefault | None:
        # Searching inside brace content mistakes JSON fields for references.
        if match := _REFERENCE_PATTERN.match(value):
            settings = match.groupdict()
            try:
                return self._load_first_source(match, conf_args)
            except KeyError:  # if the lookup failed replace - else keep
                if (default := settings["default"]) is None:
                    return None  # keep original text, consistent with ini loader behavior
                start = match.start("default")
                if isinstance(value, HostText):
                    # A colon from a host value never starts the default.
                    if (colon := value.find_config(":", start - 1)) == -1:
                        return None
                    start = colon + 1
                    default = value.fragment(start, match.end("default"))
                return ConfigDefault(text=default, start=start, start_is_offset=True)
        return None  # not a reference, such as the {} of a format string

    def _load_first_source(self, match: re.Match[str], conf_args: ConfigLoadArgs) -> str | None:
        error: KeyError | None = None
        for src in self._config_value_sources(match["section"], conf_args.env_name):
            try:
                return self._load_reference_value(src, match["key"], conf_args)
            except KeyError as exc:  # if fails, keep trying maybe another source can satisfy
                error = exc
        if error is not None:
            raise error
        return None

    def _config_value_sources(self, sec: str | None, current_env: str | None) -> Iterator[ConfigSet | _RawLoader]:
        if sec is None:
            if current_env is not None:  # pragma: no branch  # other outcome untested
                yield self.conf.get_env(current_env, package=None)
            yield self.conf.core
            return

        section = cast("TomlSection", self.loader.section)
        env_prefix = section.env_prefix()
        env_section_prefix = env_prefix + section.SEP
        if sec == env_prefix or sec.startswith(env_section_prefix):
            yield self.conf.get_env(sec[len(env_section_prefix) :], package=None)
        else:
            yield _RawLoader(self.loader, sec)
        if sec == section.core_prefix():
            yield self.conf.core  # try via registered configs

    def _load_reference_value(self, src: ConfigSet | _RawLoader, key: str, conf_args: ConfigLoadArgs) -> str:
        if isinstance(src, _RawLoader):
            return RawText(stringify(src.load(key, conf_args.chain))[0])
        if (
            isinstance(src, EnvConfigSet)
            and key == "install_command"
            and self.command
            and conf_args.chain
            and conf_args.chain[-1].endswith(".install_command")
        ):
            template: Final[Command] = src.configured_install_command(conf_args.chain)
            # without the slot, a quoted reference works with the finished value alone
            if isinstance(template, Command) and any(
                arg == "{packages}" and not isinstance(arg, InstallLiteral) for arg in template.args
            ):
                return stringify_install_command(template)
        return stringify_reference(
            src.set_env_lines(conf_args.chain)
            if isinstance(src, EnvConfigSet) and key in {"set_env", "setenv"}
            else src.load(key, conf_args.chain),
            constant=src.is_constant(key),
            glob_pattern=conf_args.glob_pattern,
        )


class _RawLoader:
    def __init__(self, loader: TomlLoader, section: str) -> None:
        self._loader = loader
        self._section = section

    def load(  # override signature
        self,
        item: str,
        chain: list[str] | None = None,  # ruff:ignore[unused-method-parameter]  # override signature
    ) -> TomlTypes:
        return self._loader.load_raw_from_root(f"{self._section}{self._loader.section.SEP}{item}")


def _parse_arg(value: TomlTypes) -> MatchArg:
    return find_replace_expr(value if isinstance(value, MatchExpression) else validate(value, str))


def _replace_glob_toml(conf: Config | None, value: dict[str, TomlTypes], *, requirement: bool) -> list[TomlTypes] | str:
    pattern = validate(value.get("pattern"), str)
    if not pattern:
        msg = "No pattern was supplied in glob replacement"
        raise MatchError(msg)
    if conf is not None and not Path(pattern).is_absolute():
        pattern = str(Path(glob.escape(str(conf.core["tox_root"]))) / pattern)
    extending = value.get("extend", False)
    if matches := sorted(glob.glob(pattern, recursive=True)):  # ruff:ignore[glob]  # matches user pattern
        if requirement:
            matches = [protect_env_variables(match) for match in matches]
        extended: list[TomlTypes] = list(matches)
        return extended if extending else " ".join(matches)
    default = value.get("default")
    if default is None:
        return [] if extending else ""
    return validate(default, list) if extending else validate(default, str)


def _replace_if_toml(
    value: dict[str, TomlTypes], unroll: Unroll, depth: int, factors: set[str], *, skip_str: bool
) -> TomlTypes:
    condition = value.get("condition")
    if not condition or not isinstance(condition, str):
        msg = "No condition was supplied in if replacement"
        raise MatchError(msg)
    if "then" not in value:
        msg = "No 'then' value was supplied in if replacement"
        raise MatchError(msg)
    try:
        tree = ast.parse(condition, mode="eval")
    except SyntaxError:
        msg = f"Invalid condition expression: {condition}"
        raise MatchError(msg) from None
    matched = bool(_eval_condition_node(tree.body, condition, factors, unroll.args.env_name))
    return unroll(value["then"] if matched else value.get("else", ""), depth, skip_str=skip_str)


def _eval_condition_node(node: ast.expr, expr: str, factors: set[str], env_name: str | None) -> str | bool:
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            return all(bool(_eval_condition_node(v, expr, factors, env_name)) for v in node.values)
        return any(bool(_eval_condition_node(v, expr, factors, env_name)) for v in node.values)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not bool(_eval_condition_node(node.operand, expr, factors, env_name))
    if isinstance(node, ast.Compare):
        return _eval_compare(node, expr, factors, env_name)
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if (lookup_result := _try_lookup_or_name(node, factors, env_name)) is not None:
        return lookup_result
    msg = f"Unsupported expression in condition: {ast.dump(node)}"
    raise MatchError(msg)


def _eval_compare(node: ast.Compare, expr: str, factors: set[str], env_name: str | None) -> bool:
    if len(node.ops) != 1 or len(node.comparators) != 1:
        msg = f"Unsupported expression in condition: {ast.dump(node)}"
        raise MatchError(msg)
    left = _eval_condition_node(node.left, expr, factors, env_name)
    right = _eval_condition_node(node.comparators[0], expr, factors, env_name)
    if isinstance(node.ops[0], ast.Eq):
        return left == right
    if isinstance(node.ops[0], ast.NotEq):
        return left != right
    msg = f"Unsupported comparison operator in condition: {expr}"
    raise MatchError(msg)


def _try_lookup_or_name(node: ast.expr, factors: set[str], env_name: str | None) -> str | bool | None:
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return _lookup_namespace(node.value.id, node.attr, factors)
    if (
        isinstance(node, ast.Subscript)
        and isinstance(node.value, ast.Name)
        and isinstance(node.slice, ast.Constant)
        and isinstance(node.slice.value, str)
    ):
        return _lookup_namespace(node.value.id, node.slice.value, factors)
    if isinstance(node, ast.Name) and node.id == "env_name":
        return env_name or ""
    return None


def _lookup_namespace(namespace: str, key: str, factors: set[str]) -> str | bool:
    if namespace == "env":
        return os.environ.get(key, "")
    if namespace == "factor":
        return key in factors
    msg = f"Unsupported namespace in condition: {namespace} (expected 'env' or 'factor')"
    raise MatchError(msg)


_REFERENCE_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"""
    (?P<section_ref>\[(?P<section>.*)])? # section of the reference
    (?P<key>[-a-zA-Z0-9_]+) # key
    (?P<default_ref>:(?P<default>.*))? # default value
    $
""",
    re.VERBOSE,
)
_REFERENCE_SPECIAL: Final[re.Pattern[str]] = re.compile(r"[{}\[\]]")


__all__ = [
    "TomlReplaceLoader",
    "Unroll",
]
