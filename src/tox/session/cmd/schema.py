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
from typing import TYPE_CHECKING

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
            "replace_env": {
                "type": "object",
                "description": "substitute the value of an environment variable",
                "properties": {
                    "replace": {"const": "env"},
                    "name": {"type": "string"},
                    "default": {
                        "oneOf": [
                            {"type": "string"},
                            {"type": "array", "items": {"$ref": "#/definitions/subs"}},
                        ]
                    },
                    "extend": {"type": "boolean"},
                    "marker": {"type": "string"},
                },
                "required": ["replace", "name"],
                "additionalProperties": False,
            },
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
            "replace_glob": {
                "type": "object",
                "description": "substitute matches of a filesystem glob pattern",
                "properties": {
                    "replace": {"const": "glob"},
                    "pattern": {"type": "string"},
                    "default": {
                        "oneOf": [
                            {"type": "string"},
                            {"type": "array", "items": {"$ref": "#/definitions/subs"}},
                        ]
                    },
                    "extend": {"type": "boolean"},
                    "marker": {"type": "string"},
                },
                "required": ["replace", "pattern"],
                "additionalProperties": False,
            },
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
            schema = _process_type(of_type)
        except ValueError:
            print(name, "has unrecoginsed type:", of_type, file=sys.stderr)  # ruff:ignore[print]  # terminal output
        else:
            if name == "runner" and of_type is str and path == "#/properties/env_run_base/properties":
                # A marker wraps the result in a table, but a runner must resolve to a string.
                constraints = {
                    "type": "object",
                    "properties": {"then": schema, "else": schema, "marker": False},
                    "additionalProperties": True,  # replace_if checks the remaining keys
                }
                schema = {"anyOf": [schema, {"allOf": [{"$ref": "#/definitions/replace_if"}, constraints]}]}
            properties[name] = {**schema, "description": desc}
        for alias in aliases:
            properties[alias] = {
                "$ref": f"{path}/{name}",
                "description": f"Deprecated: use {name!r} instead",
                "deprecated": True,
            }
    return properties


# one dispatch over all schema types
def _process_type(of_type: typing.Any) -> dict[str, typing.Any]:  # ruff:ignore[complex-structure, too-many-return-statements, too-many-branches]  # simplint: ignore[imprecise-annotation]  # walks any typing construct
    if of_type is tox.tox_env.python.pip.req_file.PythonDeps:
        return {
            "oneOf": [
                {"type": "string"},
                {"type": "array", "items": {"$ref": "#/definitions/subs"}},
            ]
        }
    if of_type in {
        Path,
        str,
        packaging.version.Version,
        packaging.requirements.Requirement,
        tox.tox_env.python.pip.req_file.PythonConstraints,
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
            "type": "object",
            "additionalProperties": {"$ref": "#/definitions/subs"},
        }
    if typing.get_origin(of_type) is dict:
        return {
            "type": "object",
            "additionalProperties": {**_process_type(typing.get_args(of_type)[1])},
        }
    msg = f"Unknown type: {of_type}"
    raise ValueError(msg)
