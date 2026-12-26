"""Generate schema for tox configuration, respecting the current plugins."""

from __future__ import annotations

__lazy_modules__ = [
    "json",
    "packaging.requirements",
    "packaging.version",
    "pathlib",
    "tox.config.cli.parser",
    "tox.config.set_env",
    "tox.config.types",
    "tox.tox_env.python.pip.req_file",
    "types",
]

import json
import sys
import typing
from pathlib import Path
from types import UnionType
from typing import TYPE_CHECKING, cast

import packaging.requirements
import packaging.version

import tox.config.set_env
import tox.config.types
import tox.tox_env.python.pip.req_file
from tox.config.cli.parser import CORE
from tox.plugin import impl

if TYPE_CHECKING:
    from tox.config.cli.parser import ToxParser
    from tox.config.sets import ConfigSet
    from tox.session.state import State
    from tox.util.json_types import JsonValue


@impl
def tox_add_option(parser: ToxParser) -> None:
    """Add the ``schema`` sub-command to the command line parser.

    :param parser: the parser to add the sub-command to

    """
    our = parser.add_command(
        "schema", [], "Generate schema for tox configuration", gen_schema, inherit=frozenset({CORE})
    )
    our.add_argument("--strict", action="store_true", help="Disallow extra properties in configuration")


def gen_schema(state: State) -> int:
    """Print the JSON schema of the tox configuration.

    :param state: the state of the run

    :returns: the exit code

    """
    core = state.conf.core
    strict = state.conf.options.strict

    # Use any available run environment for introspection (fall back to "py" which is always defined)
    env_name = next(state.envs.iter(only_active=False), "py")
    env_properties = _get_schema(state.envs[env_name].conf, path="#/properties/env_run_base/properties")

    properties = _get_schema(core, path="#/properties")

    # This accesses plugins that register new sections (like tox-gh)
    # Accessing a private member since this is not exposed yet and the
    # interface includes the internal storage tuple
    sections = {
        key: conf
        for s, conf in state.conf._key_to_conf_set.items()  # ruff:ignore[private-member-access]  # internal access
        if (key := s[0].split(".")[0]) not in {"env_run_base", "env_pkg_base", "env"}
    }
    for key, conf in sections.items():
        properties[key] = {
            "type": "object",
            "additionalProperties": not strict,
            "properties": _get_schema(conf, path=f"#/properties/{key}/properties"),
        }

    docs_base = "https://tox.wiki/en/stable"
    json_schema = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "$id": "https://raw.githubusercontent.com/tox-dev/tox/main/src/tox/tox.schema.json",
        "title": "tox configuration",
        "description": "tox configuration file (tox.toml or [tool.tox] in pyproject.toml)",
        "x-taplo": {"links": {"key": f"{docs_base}/config.html"}},
        "type": "object",
        "properties": {
            **properties,
            "env_run_base": {
                "type": "object",
                "description": "base configuration for run environments",
                "x-taplo": {"links": {"key": f"{docs_base}/config.html#run-environment"}},
                "properties": env_properties,
                "additionalProperties": not strict,
            },
            "env_pkg_base": {
                "type": "object",
                "$ref": "#/properties/env_run_base",
                "description": "base configuration for packaging environments",
                "x-taplo": {"links": {"key": f"{docs_base}/config.html#packaging-environment"}},
                "additionalProperties": not strict,
            },
            "env": {
                "type": "object",
                "description": "per-environment overrides (keyed by environment name)",
                "x-taplo": {"links": {"key": f"{docs_base}/config.html#run-environment"}},
                "patternProperties": {"^.*$": {"$ref": "#/properties/env_run_base"}},
            },
            "legacy_tox_ini": {
                "type": "string",
                "description": "tox configuration in INI format embedded in a TOML file",
                "x-taplo": {"links": {"key": f"{docs_base}/config.html#pyproject-toml-ini"}},
            },
        },
        "additionalProperties": not strict,
        "definitions": {
            "subs": {
                "anyOf": [
                    {"type": "string"},
                    {"$ref": "#/definitions/replace_env"},
                    {"$ref": "#/definitions/replace_ref"},
                    {"$ref": "#/definitions/replace_posargs"},
                    {"$ref": "#/definitions/replace_glob"},
                    {"$ref": "#/definitions/replace_if"},
                ],
            },
            "replace_env": _replace_env({"$ref": "#/definitions/text_value"}),
            "replace_ref": {
                "type": "object",
                "description": "substitute the value of another configuration key",
                "properties": {
                    "replace": {"const": "ref"},
                    "of": {"type": "array", "items": {"type": "string"}},
                    "env": {"type": "string"},
                    "key": {"type": "string"},
                    "default": {
                        "oneOf": [
                            {"type": "string"},
                            {"type": "array", "items": {"$ref": "#/definitions/subs"}},
                        ]
                    },
                    "extend": {"type": "boolean"},
                    "marker": {"type": "string"},
                },
                "required": ["replace"],
                "additionalProperties": False,
            },
            "replace_posargs": {
                "type": "object",
                "description": "substitute the positional arguments passed to tox",
                "properties": {
                    "replace": {"const": "posargs"},
                    "default": {"type": "array", "items": {"$ref": "#/definitions/subs"}},
                    "substitute": {"type": "boolean", "default": False},
                    "extend": {"type": "boolean"},
                    "marker": {"type": "string"},
                },
                "required": ["replace"],
                "additionalProperties": False,
            },
            "replace_glob": _replace_glob(
                pattern={"$ref": "#/definitions/text_value"},
                default={
                    "anyOf": [
                        {"$ref": "#/definitions/text_value"},
                        {"type": "array", "items": {"$ref": "#/definitions/subs"}},
                        {"$ref": "#/definitions/list_replacement"},
                    ]
                },
            ),
            "replace_if": {
                "type": "object",
                "description": "conditional substitution based on env vars, factors, or env_name",
                "properties": {
                    "replace": {"const": "if"},
                    "condition": {"type": "string"},
                    "then": True,
                    "else": True,
                    "extend": {"type": "boolean"},
                    "marker": {"type": "string"},
                },
                "required": ["replace", "condition", "then"],
                "additionalProperties": False,
            },
            "ref_replacement": {
                "description": "substitute the value of another configuration key",
                "type": "object",
                "allOf": [{"$ref": "#/definitions/replace_ref"}],
                "properties": {"marker": False},
            },
            "text_replacement": {
                "description": "a replacement that yields text",
                "type": "object",
                "anyOf": [
                    {"$ref": "#/definitions/replace_env"},
                    {
                        "type": "object",
                        "allOf": [{"$ref": "#/definitions/replace_glob"}],
                        "properties": {"extend": {"const": False}},
                    },
                ],
                "properties": {"marker": False},
            },
            "list_replacement": {
                "description": "a replacement that yields a list of strings",
                "type": "object",
                "anyOf": [
                    {"$ref": "#/definitions/replace_posargs"},
                    {
                        "type": "object",
                        "allOf": [{"$ref": "#/definitions/replace_glob"}],
                        "properties": {"extend": {"const": True}},
                        "required": ["extend"],
                    },
                ],
                "properties": {"marker": False},
            },
            "text_value": {
                "description": "text, or a replacement that tox resolves to text first",
                "anyOf": [
                    {"type": "string"},
                    {
                        "type": "object",
                        "anyOf": [
                            {"$ref": "#/definitions/replace_env"},
                            {"$ref": "#/definitions/replace_ref"},
                            {
                                "type": "object",
                                "allOf": [{"$ref": "#/definitions/replace_glob"}],
                                "properties": {"extend": {"const": False}},
                            },
                            {"$ref": "#/definitions/replace_if"},
                        ],
                        "properties": {"marker": False},
                    },
                ],
            },
            "set_env_value": {
                "description": "a set_env variable: text, a replacement resolved when read, or a marked value",
                "anyOf": [
                    {"type": "string"},
                    {"$ref": "#/definitions/set_env_replace_env"},
                    {"$ref": "#/definitions/replace_ref"},
                    {"$ref": "#/definitions/set_env_replace_glob"},
                    {
                        "type": "object",
                        "allOf": [{"$ref": "#/definitions/replace_if"}],
                        "properties": {
                            "then": {"$ref": "#/definitions/set_env_value"},
                            "else": {"$ref": "#/definitions/set_env_value"},
                            "marker": {"const": ""},
                        },
                    },
                    {
                        # a marked if wraps its branch in a marked value, which cannot hold another marked value
                        "type": "object",
                        "allOf": [{"$ref": "#/definitions/replace_if"}],
                        "properties": {
                            "then": {"$ref": "#/definitions/set_env_text"},
                            "else": {"$ref": "#/definitions/set_env_text"},
                            "marker": {"type": "string", "minLength": 1},
                        },
                        "required": ["marker"],
                    },
                    {
                        "type": "object",
                        "description": "a value set only where the marker holds",
                        "properties": {
                            "value": {"$ref": "#/definitions/set_env_text"},
                            "marker": {"type": "string"},
                        },
                        "required": ["value"],
                        "additionalProperties": False,
                    },
                ],
            },
            "set_env_replace_env": _replace_env({"$ref": "#/definitions/set_env_text"}),
            "set_env_text": {
                # set_env resolves these when read and needs text, which an extend glob yields there too
                "description": "unmarked text in set_env",
                "anyOf": [
                    {"type": "string"},
                    {
                        "type": "object",
                        "anyOf": [
                            {"$ref": "#/definitions/set_env_replace_env"},
                            {"$ref": "#/definitions/replace_ref"},
                            {"$ref": "#/definitions/set_env_replace_glob"},
                            {
                                "type": "object",
                                "allOf": [{"$ref": "#/definitions/replace_if"}],
                                "properties": {
                                    "then": {"$ref": "#/definitions/set_env_text"},
                                    "else": {"$ref": "#/definitions/set_env_text"},
                                },
                            },
                        ],
                        "properties": {"marker": {"const": ""}},
                    },
                ],
            },
            "set_env_replace_glob": _replace_glob(
                pattern={"$ref": "#/definitions/set_env_text"}, default={"$ref": "#/definitions/set_env_text"}
            ),
            "set_env_table": {
                "type": "object",
                "additionalProperties": {"$ref": "#/definitions/set_env_value"},
                # a table whose replace key names a replacement is that replacement, not a variable called replace
                "not": {
                    "type": "object",
                    "properties": {"replace": {"enum": ["env", "ref", "posargs", "glob", "if"]}},
                    "required": ["replace"],
                },
            },
            "set_env_ref": {
                "type": "object",
                "description": "the set_env of another configuration section",
                "properties": {
                    "replace": {"const": "ref"},
                    "of": {"type": "array", "items": {"type": "string"}},
                    "default": {
                        "oneOf": [
                            {"type": "string"},
                            {"type": "array", "items": {"$ref": "#/definitions/subs"}},
                        ]
                    },
                    "extend": {"type": "boolean"},
                },
                "required": ["replace", "of"],
                "additionalProperties": False,
            },
            "set_env_item": {
                "description": "a set_env list entry: a table, or a replacement that yields tables",
                "anyOf": [
                    {"$ref": "#/definitions/set_env_table"},
                    {"$ref": "#/definitions/set_env_ref"},
                    {
                        "type": "object",
                        "allOf": [{"$ref": "#/definitions/set_env_entry"}],
                        "properties": {"extend": {"const": False}},
                    },
                    {
                        "type": "object",
                        "allOf": [{"$ref": "#/definitions/set_env_entries"}],
                        "properties": {"extend": {"const": True}},
                        "required": ["extend"],
                    },
                ],
            },
            "set_env_entry": {
                "description": "what a set_env list entry without extend resolves to: one table",
                "anyOf": [
                    {"$ref": "#/definitions/set_env_table"},
                    {"$ref": "#/definitions/set_env_ref"},
                    {
                        # a nested if returns its branch, the list entry around it decides the shape
                        "type": "object",
                        "allOf": [{"$ref": "#/definitions/replace_if"}],
                        "properties": {
                            "then": {"$ref": "#/definitions/set_env_entry"},
                            "else": {"$ref": "#/definitions/set_env_entry"},
                            "marker": False,
                        },
                    },
                ],
            },
            "set_env_entries": {
                "description": "what a set_env list entry with extend = true resolves to: a list of entries",
                "anyOf": [
                    {"type": "array", "items": {"$ref": "#/definitions/set_env_item"}},
                    {"const": "", "description": "an empty branch, which adds nothing"},
                    {"$ref": "#/definitions/set_env_ref"},
                    {
                        "type": "object",
                        "allOf": [{"$ref": "#/definitions/replace_if"}],
                        "properties": {
                            "then": {"$ref": "#/definitions/set_env_entries"},
                            "else": {"$ref": "#/definitions/set_env_entries"},
                            "marker": False,
                        },
                    },
                ],
            },
            "constraints_item": {
                "description": "a constraints list entry: text, or a replacement that yields entries",
                "anyOf": [
                    {"type": "string"},
                    {
                        "type": "object",
                        "allOf": [{"$ref": "#/definitions/constraints_entry"}],
                        "properties": {"extend": {"const": False}},
                    },
                    {
                        "type": "object",
                        "allOf": [{"$ref": "#/definitions/constraints_entries"}],
                        "properties": {"extend": {"const": True}},
                        "required": ["extend"],
                    },
                ],
            },
            "constraints_entry": {
                "description": "what a constraints list entry without extend resolves to: text",
                "anyOf": [
                    {"type": "string"},
                    {"$ref": "#/definitions/ref_replacement"},
                    {"$ref": "#/definitions/text_replacement"},
                    {
                        # a nested if returns its branch, the list entry around it decides the shape
                        "type": "object",
                        "allOf": [{"$ref": "#/definitions/replace_if"}],
                        "properties": {
                            "then": {"$ref": "#/definitions/constraints_entry"},
                            "else": {"$ref": "#/definitions/constraints_entry"},
                            "marker": False,
                        },
                    },
                ],
            },
            "constraints_entries": {
                "description": "what a constraints list entry with extend = true resolves to: text or entries",
                "anyOf": [
                    {"type": "string"},
                    {"type": "array", "items": {"$ref": "#/definitions/constraints_item"}},
                    {"$ref": "#/definitions/ref_replacement"},
                    {"$ref": "#/definitions/text_replacement"},
                    {"$ref": "#/definitions/list_replacement"},
                    {
                        "type": "object",
                        "allOf": [{"$ref": "#/definitions/replace_if"}],
                        "properties": {
                            "then": {"$ref": "#/definitions/constraints_entries"},
                            "else": {"$ref": "#/definitions/constraints_entries"},
                            "marker": False,
                        },
                    },
                ],
            },
            "replace_object": {
                "description": "any of the table-form replacements; usable wherever a list item can be a replacement",
                "anyOf": [
                    {"$ref": "#/definitions/replace_env"},
                    {"$ref": "#/definitions/replace_ref"},
                    {"$ref": "#/definitions/replace_posargs"},
                    {"$ref": "#/definitions/replace_glob"},
                    {"$ref": "#/definitions/replace_if"},
                ],
            },
            "factor_range_dict": {
                "type": "object",
                "required": ["prefix"],
                "properties": {
                    "prefix": {"type": "string"},
                    "start": {"type": "integer"},
                    "stop": {"type": "integer"},
                    "default": {"type": "string"},
                },
                "additionalProperties": False,
                "description": "range factor group: expands to prefix+N for N in [start, stop]",
            },
            "factor_values_dict": {
                "type": "object",
                "required": ["values"],
                "properties": {
                    "values": {"type": "array", "items": {"type": "string"}},
                    "default": {"type": "string"},
                },
                "additionalProperties": False,
                "description": "factor group with an explicit list and a default used when none of it is active",
            },
            "factor_labeled_dict": {
                "type": "object",
                "minProperties": 1,
                "maxProperties": 1,
                # ``properties`` declares the key so ajv strict mode can see it; ``{}`` adds no constraint of its own
                "not": {"properties": {"prefix": {}}, "required": ["prefix"]},
                "additionalProperties": {
                    "oneOf": [
                        {"type": "array", "items": {"type": "string"}},
                        {"$ref": "#/definitions/factor_range_dict"},
                        {"$ref": "#/definitions/factor_values_dict"},
                    ]
                },
                "description": "labeled factor group for {factor:label} substitution",
            },
            "product_factor_group": {
                "oneOf": [
                    {"type": "array", "items": {"type": "string"}},
                    {"$ref": "#/definitions/factor_range_dict"},
                    {"$ref": "#/definitions/factor_labeled_dict"},
                ],
            },
            "env_list_item": {
                "oneOf": [
                    {"$ref": "#/definitions/subs"},
                    {
                        "type": "object",
                        "required": ["product"],
                        "properties": {
                            "product": {
                                "type": "array",
                                "items": {"$ref": "#/definitions/product_factor_group"},
                                "description": "factor groups for cartesian product expansion",
                            },
                            "exclude": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "environment names to exclude from product",
                            },
                        },
                        "additionalProperties": False,
                    },
                    {"$ref": "#/definitions/factor_range_dict"},
                    {"$ref": "#/definitions/factor_labeled_dict"},
                ],
            },
        },
    }
    print(json.dumps(json_schema, indent=2))  # ruff:ignore[print]  # terminal output
    return 0


def _get_schema(conf: ConfigSet, path: str) -> dict[str, dict[str, JsonValue]]:
    properties: dict[str, dict[str, JsonValue]] = {}
    for definition in conf.get_configs():
        name, *aliases = definition.keys
        if (of_type := getattr(definition, "of_type", None)) is None:
            continue
        desc = getattr(definition, "desc", None)
        try:
            properties[name] = {**_with_replacements(of_type, f"{path}/{name}"), "description": desc}
        except ValueError:
            print(name, "has unrecoginsed type:", of_type, file=sys.stderr)  # ruff:ignore[print]  # terminal output
        for alias in aliases:
            properties[alias] = {
                "$ref": f"{path}/{name}",
                "description": f"Deprecated: use {name!r} instead",
                "deprecated": True,
            }
    return properties


def _with_replacements(
    of_type: typing.Any,  # simplint: ignore[imprecise-annotation]  # walks any typing construct
    ref: str,
) -> dict[str, JsonValue]:
    schema = _process_type(of_type)
    if typing.get_origin(of_type) is dict:
        value_ref = f"{ref}/anyOf/0/additionalProperties"
        schema["additionalProperties"] = _with_replacements(typing.get_args(of_type)[1], value_ref)
    # set_env defers an env or glob replacement to read time, so neither yields the text a set_env string needs
    return {"anyOf": [schema, *_replacements(schema, ref, text=of_type is not tox.config.set_env.SetEnv)]}


# one dispatch over all schema types
def _process_type(of_type: typing.Any) -> dict[str, typing.Any]:  # ruff:ignore[complex-structure, too-many-return-statements, too-many-branches]  # simplint: ignore[imprecise-annotation]  # walks any typing construct
    if of_type is tox.tox_env.python.pip.req_file.PythonDeps:
        return {
            "oneOf": [
                {"type": "string"},
                {"type": "array", "items": {"$ref": "#/definitions/subs"}},
            ]
        }
    if of_type is tox.tox_env.python.pip.req_file.PythonConstraints:
        return {
            "oneOf": [
                {"type": "string"},
                {"type": "array", "items": {"$ref": "#/definitions/constraints_item"}},
            ]
        }
    if of_type in {
        Path,
        str,
        packaging.version.Version,
        packaging.requirements.Requirement,
    }:
        return {"type": "string"}
    if typing.get_origin(of_type) is typing.Union or isinstance(of_type, UnionType):
        types = [x for x in typing.get_args(of_type) if x is not type(None)]
        if len(types) == 1:
            return _process_type(types[0])
        return {"oneOf": [_process_type(t) for t in types]}
    if of_type is bool:
        return {"type": "boolean"}
    if of_type is int:
        return {"type": "integer", "minimum": 0}
    if of_type is float:
        return {"type": "number"}
    if typing.get_origin(of_type) is typing.Literal:
        return {"enum": list(typing.get_args(of_type))}
    if of_type is tox.config.types.EnvList:
        return {"type": "array", "items": {"$ref": "#/definitions/env_list_item"}}
    if of_type is tox.config.types.Command:
        return {"type": "array", "items": {"$ref": "#/definitions/subs"}}
    if typing.get_origin(of_type) in {list, set}:
        if typing.get_args(of_type)[0] in {str, packaging.requirements.Requirement}:
            return {"type": "array", "items": {"$ref": "#/definitions/subs"}}
        if typing.get_args(of_type)[0] is tox.config.types.Command:
            return {
                "type": "array",
                "items": {
                    "oneOf": [
                        _process_type(typing.get_args(of_type)[0]),
                        {"$ref": "#/definitions/replace_object"},
                    ]
                },
            }
        msg = f"Unknown list type: {of_type}"
        raise ValueError(msg)
    if of_type is tox.config.set_env.SetEnv:
        return {
            "oneOf": [
                {"type": "string"},
                {"$ref": "#/definitions/set_env_table"},
                {"type": "array", "items": {"$ref": "#/definitions/set_env_item"}},
            ]
        }
    if typing.get_origin(of_type) is dict:
        return {
            "type": "object",
            "additionalProperties": {**_process_type(typing.get_args(of_type)[1])},
        }
    msg = f"Unknown type: {of_type}"
    raise ValueError(msg)


def _replacements(schema: dict[str, JsonValue], ref: str, *, text: bool) -> list[dict[str, JsonValue]]:
    # env and plain glob yield text, posargs and extend glob a list; a marker wraps the result in a table no key accepts
    members = cast("list[dict[str, JsonValue]]", schema.get("oneOf", [schema]))
    replace_if: dict[str, JsonValue] = {
        "type": "object",
        "allOf": [{"$ref": "#/definitions/replace_if"}],
        "properties": {"then": {"$ref": ref}, "else": {"$ref": ref}, "marker": False},
    }
    forms: list[dict[str, JsonValue]] = [{"$ref": "#/definitions/ref_replacement"}, replace_if]
    text_types = {"string", "integer", "number"}
    if text and any(member.get("type") in text_types or "enum" in member for member in members):
        forms.append({"$ref": "#/definitions/text_replacement"})
    string_items = (
        {"$ref": "#/definitions/subs"},
        {"$ref": "#/definitions/constraints_item"},
        {"$ref": "#/definitions/env_list_item"},
    )
    if any(member.get("items") in string_items for member in members):
        forms.append({"$ref": "#/definitions/list_replacement"})
    return forms


def _replace_env(default: JsonValue) -> dict[str, JsonValue]:
    return {
        "type": "object",
        "description": "substitute the value of an environment variable",
        "properties": {
            "replace": {"const": "env"},
            "name": {"type": "string"},
            "default": default,
            "extend": {"type": "boolean"},
            "marker": {"type": "string"},
        },
        "required": ["replace", "name"],
        "additionalProperties": False,
    }


def _replace_glob(*, pattern: JsonValue, default: JsonValue) -> dict[str, JsonValue]:
    return {
        "type": "object",
        "description": "substitute matches of a filesystem glob pattern",
        "properties": {
            "replace": {"const": "glob"},
            "pattern": pattern,
            "default": default,
            "extend": {"type": "boolean"},
            "marker": {"type": "string"},
        },
        "required": ["replace", "pattern"],
        "additionalProperties": False,
    }
