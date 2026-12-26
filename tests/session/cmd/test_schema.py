from __future__ import annotations

import json
import re
import shutil
import subprocess
import sysconfig
from collections.abc import Mapping, Sequence
from pathlib import Path
from textwrap import dedent
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, NamedTuple, Protocol, cast

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator

    from tox.pytest import MonkeyPatch, ToxProjectCreator
    from tox.util.json_types import JsonValue


class LintWorkspace(Protocol):
    def __call__(self, filename: str, content: str, tombi_cfg: str = ..., *, returncode: int = ...) -> str: ...


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return Path(__file__).parents[3]


@pytest.fixture(scope="session")
def schema_path(repo_root: Path) -> Path:
    return repo_root / "src" / "tox" / "tox.schema.json"


@pytest.fixture(scope="session")
def replace_py(repo_root: Path) -> Path:
    return repo_root / "src" / "tox" / "config" / "loader" / "toml" / "_replace.py"


@pytest.fixture(scope="session")
def default_tombi_cfg() -> str:
    # empty catalog: tombi's bundled pyproject.json schema $refs an external partial-tox.json it cannot
    # fetch under --offline, so leaving the default catalog on turns that miss into an error-on-warnings failure
    return dedent("""\
        [schema.catalog]
        paths = []

        [[schemas]]
        path = "tox.schema.json"
        include = ["tox.toml"]
    """)


@pytest.fixture(scope="session")
def committed_schema(
    schema_path: Path,
) -> dict[str, Any]:  # simplint: ignore[imprecise-annotation]  # the committed schema has any JSON shape
    return json.loads(schema_path.read_text(encoding="utf-8"))


_IMPLEMENTED_REPLACE_TYPES_PATTERN: Final[re.Pattern[str]] = re.compile(r'replace_type == "([a-z]+)"')


@pytest.fixture(scope="session")
def implemented_replace_types(replace_py: Path) -> set[str]:
    # Replace tokens parsed out of the loader implementation.
    return set(_IMPLEMENTED_REPLACE_TYPES_PATTERN.findall(replace_py.read_text(encoding="utf-8")))


@pytest.fixture(scope="session")
def replace_form_content() -> dict[str, str]:
    # Each replace form rendered as a minimal `tox.toml` snippet that exercises it.
    return {
        "env": dedent("""\
            [env_run_base]
            deps = [{ replace = "env", name = "DEPS_PIN", default = "pytest" }]
            change_dir = { replace = "env", name = "WORK_DIR", default = "tests" }
            description = { replace = "env", name = "DESCRIPTION", extend = true }
            env_dir = { replace = "env", name = "ENV_DIR", default = { replace = "env", name = "FALLBACK_DIR" } }
            set_env.WIN = { value = { replace = "env", name = "WIN_VALUE" }, marker = "os_name == 'nt'" }

            [env_run_base.set_env.FILES]
            replace = "env"
            name = "FILES"
            default = { replace = "glob", pattern = "*.txt", extend = true }

            [env_run_base.set_env.NESTED]
            replace = "env"
            name = "NESTED"
            default = { replace = "env", name = "FILES", default = { replace = "glob", pattern = "*", extend = true } }

            [env_run_base.set_env.PICKED]
            replace = "if"
            condition = "env.CI"
            then = { value = "ci", marker = "os_name == 'nt'" }
            else = { replace = "env", name = "PICKED", marker = "os_name == 'posix'" }

            [env_run_base.set_env.ONLY_POSIX]
            replace = "if"
            condition = "env.CI"
            marker = "os_name == 'posix'"
            then = { replace = "env", name = "ONLY_POSIX", default = "ci" }

            [env_run_base.set_env.HOME_ON_POSIX]
            value = { replace = "env", name = "HOME", marker = "" }
            marker = "os_name == 'posix'"
        """),
        "ref": dedent("""\
            labels = { ci = { replace = "ref", of = ["env_list"] } }

            [env_run_base]
            deps = [{ replace = "ref", of = ["env_run_base", "deps"] }]
            pip_pre = { replace = "ref", of = ["env_run_base", "skip_install"] }
            set_env = [
              { replace = "ref", of = ["env", "base", "set_env"], default = "" },
              { replace = "if", condition = "env.CI", then = [{ CI = "1" }], else = "", extend = true },
              { replace = "if", condition = "env.CI", then = { replace = "ref", of = ["env", "ci", "set_env"] } },
              { replace = "if", condition = "env.CI", then = [{ replace = "ref", of = ["env", "ci"] }], extend = true },
              { replace = "if", condition = "env.CI", then = { replace = "if", condition = "env.X", then = {} } },
              { replace = "if", condition = "a", extend = true, then = { replace = "if", condition = "b", then = [] } },
              { B = "2" },
            ]
        """),
        "posargs": dedent("""\
            labels = { ci = { replace = "posargs", default = ["py"] } }

            [env_run_base]
            commands = [["pytest", { replace = "posargs", default = ["tests"], substitute = true }]]
            extras = { replace = "posargs", default = ["docs"] }
        """),
        "glob": dedent("""\
            [env_run_base]
            deps = [{ replace = "glob", pattern = "requirements*.txt", extend = true }]
            extras = { replace = "glob", pattern = "extras/*", extend = true }
            description = { replace = "glob", pattern = "*.md" }
            env_tmp_dir = { replace = "glob", pattern = { replace = "env", name = "TMP_GLOB" }, default = "tmp" }
            set_env.FILES = { replace = "glob", pattern = "*.txt", extend = true }

            [env_run_base.dependency_groups]
            replace = "glob"
            pattern = "groups/*"
            extend = true
            default = { replace = "glob", pattern = "fallback/*", extend = true }

            [env_run_base.set_env.GLOBBED]
            replace = "glob"
            pattern = "*.env"
            default = { replace = "glob", pattern = "fallback/*.env", extend = true }

            [env_run_base.set_env.FALLBACK]
            replace = "glob"
            pattern = { replace = "glob", pattern = "patterns/*", extend = true }
            default = { replace = "env", name = "FB", default = { replace = "glob", pattern = "*", extend = true } }

            [env_run_base.set_env.CHOSEN]
            replace = "env"
            name = "CHOSEN"
            default = { replace = "if", condition = "env.CI", then = "ci.env" }
        """),
        "if": dedent("""\
            env_list = ["py-pre", "py"]
            labels = { ci = { replace = "if", condition = "env.CI", then = ["py"], else = [] } }

            [env_run_base]
            runner = { replace = "if", condition = "factor.pre", then = "virtualenv", else = "virtualenv-pep-723" }
            pip_pre = { replace = "if", condition = "factor.pre", then = true }
            set_env = { replace = "if", condition = "env.CI", then = "CI=1", else = [{ A = "1" }] }
            commands_retry = { replace = "if", condition = "env.CI", then = 2, else = 0 }
            extras = { replace = "if", condition = "factor.docs", then = ["docs"], else = [] }
            commands = [
              { replace = "if", condition = "env.CI", then = [["ruff", "check"]], extend = true },
              ["pytest"],
            ]
        """),
    }


@pytest.fixture
def tombi_bin() -> str:
    # the test group installs tombi beside the interpreter, whose scripts directory is on PATH only inside tox run
    tombi: Final[str | None] = shutil.which("tombi", path=sysconfig.get_path("scripts"))
    assert tombi is not None, "tombi must be installed (declared in the test dependency group)"
    return tombi


@pytest.fixture
def lint_workspace(tmp_path: Path, tombi_bin: str, schema_path: Path, default_tombi_cfg: str) -> LintWorkspace:
    # Stage a tox config + the committed schema, assert `tombi lint` exits as expected and return its errors.
    def _run(filename: str, content: str, tombi_cfg: str = default_tombi_cfg, *, returncode: int = 0) -> str:
        shutil.copy2(schema_path, tmp_path / "tox.schema.json")
        (tmp_path / filename).write_text(content)
        (tmp_path / "tombi.toml").write_text(tombi_cfg)
        result = subprocess.run(
            [tombi_bin, "lint", "--error-on-warnings", "--offline", filename],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == returncode, f"{result.stdout}\n{result.stderr}"
        return result.stderr

    return _run


def test_show_schema_empty_dir(tox_project: ToxProjectCreator, monkeypatch: MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)

    schema = json.loads(tox_project({}).run("-qq", "schema").out)
    assert "properties" in schema
    assert "tox_root" in schema["properties"]


def test_schema_freshness(
    tox_project: ToxProjectCreator,
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
    committed_schema: dict[
        str, Any  # simplint: ignore[imprecise-annotation]  # the committed schema has any JSON shape
    ],
) -> None:
    monkeypatch.chdir(tmp_path)
    project = tox_project({
        "tox.toml": 'env_list = ["py"]',
        "pyproject.toml": '[build-system]\nrequires = ["setuptools"]\nbuild-backend = "setuptools.build_meta"',
    })
    generated = json.loads(project.run("-qq", "schema").out)
    assert generated == committed_schema, (
        "tox.schema.json is out of date — regenerate with: tox schema > src/tox/tox.schema.json"
    )


def test_schema_keywords_declare_their_type(committed_schema: Mapping[str, JsonValue]) -> None:
    # ajv strict mode, which SchemaStore runs, rejects a union type and a keyword whose type neither its subschema nor
    # one applying to the same value around it declares
    assert list(_untyped_keywords(committed_schema)) == []


def _untyped_keywords(node: JsonValue, pointer: str = "#", context: tuple[str, ...] = ()) -> Iterator[str]:
    if not isinstance(node, Mapping):
        return
    declared = cast("str | list[str]", node.get("type", []))
    declared = (declared,) if isinstance(declared, str) else tuple(declared)
    if len([name for name in declared if name != "null"]) > 1:  # ajv allows only null beside one other type
        yield f"{pointer}: union type {list(declared)}"
        return
    if context:
        yield from (
            f"{pointer}/type: {name} where the value is {'/'.join(context)}"
            for name in declared
            if name not in context and not (name == "integer" and "number" in context)
        )
    of_type = declared or context
    yield from (
        f"{pointer}/{key}: needs type {wanted}"
        for key, wanted in _KEYWORD_TYPES.items()
        if key in node and wanted not in of_type and not (wanted == "number" and "integer" in of_type)
    )
    for child, child_pointer, child_context in _subschema_children(node, pointer, of_type):
        yield from _untyped_keywords(child, child_pointer, child_context)


def _subschema_children(
    node: Mapping[str, JsonValue], pointer: str, of_type: tuple[str, ...]
) -> Iterator[tuple[JsonValue, str, tuple[str, ...]]]:
    # a child applying to the same value keeps its type
    for key in ("allOf", "anyOf", "oneOf"):
        for index, value in enumerate(node.get(key, [])):
            yield value, f"{pointer}/{key}/{index}", of_type
    # ajv compiles an if only when a then or an else can fail
    if any(not _always_valid(node.get(key, True)) for key in ("then", "else")):
        yield node.get("if"), f"{pointer}/if", of_type
    for key in ("not", "then", "else"):
        yield node.get(key), f"{pointer}/{key}", of_type
    for name, value in node.get("dependencies", {}).items():
        yield value, f"{pointer}/dependencies/{name}", of_type
    yield from _other_value_children(node, pointer)


def _always_valid(schema: JsonValue) -> bool:
    return schema is True or (isinstance(schema, Mapping) and not set(schema) - {"description", "title"})


def _other_value_children(
    node: Mapping[str, JsonValue], pointer: str
) -> Iterator[tuple[JsonValue, str, tuple[str, ...]]]:
    # a child applying to a property name sees a string, one applying to a member value starts without a type
    yield node.get("propertyNames"), f"{pointer}/propertyNames", ("string",)
    for key in ("properties", "patternProperties", "definitions"):
        for name, value in node.get(key, {}).items():
            yield value, f"{pointer}/{key}/{name}", ()
    if isinstance(items := node.get("items"), list):  # the tuple form, one schema per position
        for index, value in enumerate(items):
            yield value, f"{pointer}/items/{index}", ()
    else:
        yield items, f"{pointer}/items", ()
    for key in ("additionalProperties", "additionalItems", "contains"):
        yield node.get(key), f"{pointer}/{key}", ()


_KEYWORD_TYPES: Final[Mapping[str, str]] = MappingProxyType({
    **dict.fromkeys(("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf"), "number"),
    **dict.fromkeys(("minLength", "maxLength", "pattern", "format"), "string"),
    **dict.fromkeys(("items", "additionalItems", "contains", "minItems", "maxItems", "uniqueItems"), "array"),
    **dict.fromkeys(
        (
            "properties",
            "patternProperties",
            "additionalProperties",
            "propertyNames",
            "required",
            "dependencies",
            "minProperties",
            "maxProperties",
        ),
        "object",
    ),
})


@pytest.mark.parametrize(
    ("schema", "expected"),
    [
        pytest.param({"type": "string", "properties": {"a": {}}}, ["#/properties: needs type object"], id="wrong-type"),
        pytest.param(
            {"patternProperties": {"^a": {"type": "string"}}},
            ["#/patternProperties: needs type object"],
            id="pattern-properties",
        ),
        pytest.param(
            {"type": "array", "contains": {"required": ["a"]}},
            ["#/contains/required: needs type object"],
            id="contains",
        ),
        pytest.param(
            {"type": "object", "properties": {"a": {"type": ["string", "integer"]}}},
            ["#/properties/a: union type ['string', 'integer']"],
            id="union",
        ),
        pytest.param({"type": ["array", "null"], "minItems": 1}, [], id="nullable"),
        pytest.param(
            {"if": {"properties": {"a": {}}}, "then": {"type": "object"}},
            ["#/if/properties: needs type object"],
            id="if",
        ),
        pytest.param({"type": "object", "dependencies": {"a": {"properties": {"b": {}}}}}, [], id="dependencies"),
        pytest.param({"type": "integer", "minimum": 0}, [], id="integer-is-number"),
        pytest.param({"type": "object", "if": {"type": "string"}, "then": {}}, [], id="if-with-empty-then-type"),
        pytest.param({"type": "object", "if": {"minLength": 1}, "then": {}}, [], id="if-with-empty-then-keyword"),
        pytest.param({"type": ["string", "null"], "anyOf": [{"type": "null"}]}, [], id="nullable-context"),
        pytest.param(
            {"type": "object", "if": {"minLength": 1}, "then": {"minProperties": 1}},
            ["#/if/minLength: needs type string"],
            id="if-with-then",
        ),
        pytest.param(
            {"type": "object", "anyOf": [{"type": "string"}]},
            ["#/anyOf/0/type: string where the value is object"],
            id="type-outside-context",
        ),
        pytest.param(
            {"type": "integer", "anyOf": [{"type": "number"}]},
            ["#/anyOf/0/type: number where the value is integer"],
            id="number-inside-integer",
        ),
        pytest.param(
            {"type": "object", "propertyNames": {"minItems": 1}},
            ["#/propertyNames/minItems: needs type array"],
            id="property-names-are-strings",
        ),
        pytest.param(
            {"type": "array", "minItems": 2, "additionalItems": False, "items": [{"type": "string"}, {"required": []}]},
            ["#/items/1/required: needs type object"],
            id="tuple-items",
        ),
    ],
)
def test_untyped_keywords_follows_ajv_strict_types(schema: dict[str, JsonValue], expected: list[str]) -> None:
    # each case was checked against ajv 8 in strict mode
    assert list(_untyped_keywords(schema)) == expected


def test_schema_required_properties_are_declared(committed_schema: Mapping[str, JsonValue]) -> None:
    # ajv strict mode, which SchemaStore runs, rejects a required property the schema never declares; catching that
    # here beats hearing it from a release sync (tox-dev/tox#4051)
    undeclared = {
        pointer: sorted(set(schema.get("required", [])) - set(schema.get("properties", {})))
        for pointer, schema in _subschemas(committed_schema)
    }
    assert {pointer: names for pointer, names in undeclared.items() if names} == {}


def _subschemas(node: JsonValue, pointer: str = "#") -> Iterator[tuple[str, Mapping[str, JsonValue]]]:
    if isinstance(node, Mapping):
        yield pointer, node
        for key, value in node.items():
            yield from _subschemas(value, f"{pointer}/{key}")
    elif isinstance(node, Sequence) and not isinstance(node, str):
        for index, value in enumerate(node):
            yield from _subschemas(value, f"{pointer}/{index}")


@pytest.mark.parametrize(
    ("key", "item"),
    [
        pytest.param("deps", "subs", id="deps"),
        pytest.param("constraints", "constraints_item", id="constraints"),
    ],
)
def test_schema_allows_requirements_array(
    committed_schema: dict[
        str, Any  # simplint: ignore[imprecise-annotation]  # the committed schema has any JSON shape
    ],
    key: str,
    item: str,
) -> None:
    schema = committed_schema["properties"]["env_run_base"]["properties"][key]["anyOf"][0]

    assert {"type": "string"} in schema["oneOf"]
    assert {"type": "array", "items": {"$ref": f"#/definitions/{item}"}} in schema["oneOf"]


@pytest.fixture
def project_lint_case(request: pytest.FixtureRequest, repo_root: Path, default_tombi_cfg: str) -> _LintCase:
    # Resolve a parametrized lint case (`filename`, `content`, `tombi_cfg`) by id.
    if request.param == "tox.toml":
        return _LintCase("tox.toml", (repo_root / "tox.toml").read_text(), default_tombi_cfg)
    if request.param == "pyproject.toml":
        cfg = dedent("""\
            [schema.catalog]
            paths = []

            [[schemas]]
            root = "tool.tox"
            path = "tox.schema.json"
            include = ["pyproject.toml"]
        """)
        content = dedent("""\
            [tool.tox]
            requires = ['tox>=4']
            env_list = ['py']
            skip_missing_interpreters = true

            [tool.tox.env_run_base]
            commands = [['pytest']]
            deps = ['pytest', '-r requirements.txt']
            constraints = ['constraints.txt']

            [tool.tox.env.lint]
            commands = [['ruff', 'check', '.']]
        """)
        return _LintCase("pyproject.toml", content, cfg)
    raise ValueError(request.param)


class _LintCase(NamedTuple):
    filename: str
    content: str
    tombi_cfg: str


@pytest.mark.parametrize(
    "project_lint_case",
    [pytest.param("tox.toml", id="tox.toml"), pytest.param("pyproject.toml", id="pyproject.toml")],
    indirect=True,
)
def test_schema_tombi_lint(lint_workspace: LintWorkspace, project_lint_case: _LintCase) -> None:
    filename, content, tombi_cfg = project_lint_case
    lint_workspace(filename, content, tombi_cfg)


def test_schema_covers_every_replace_type(
    committed_schema: dict[
        str, Any  # simplint: ignore[imprecise-annotation]  # the committed schema has any JSON shape
    ],
    implemented_replace_types: set[str],
    replace_form_content: dict[str, str],
) -> None:
    # Guard: every ``replace_type == "..."`` in _replace.py needs a schema variant.
    #
    # Catches the failure mode behind issue #3939, where a new replace form (``if``) was added to the loader but never
    # wired into the JSON schema.
    in_schema = {
        name.removeprefix("replace_") for name in committed_schema["definitions"] if name.startswith("replace_")
    } - {"object"}
    assert implemented_replace_types == in_schema, (
        f"replace types in loader {implemented_replace_types} differ from schema definitions {in_schema}; "
        f"update src/tox/session/cmd/schema.py and regenerate tox.schema.json"
    )
    assert implemented_replace_types == set(replace_form_content), (
        f"replace types in loader {implemented_replace_types} differ from tombi-lint fixtures "
        f"{set(replace_form_content)}; add a sample to the replace_form_content fixture"
    )


@pytest.mark.parametrize(
    "replace_form",
    [
        pytest.param("env", id="env"),
        pytest.param("ref", id="ref"),
        pytest.param("posargs", id="posargs"),
        pytest.param("glob", id="glob"),
        pytest.param("if", id="if"),
    ],
)
def test_schema_tombi_lint_replace_forms(
    lint_workspace: LintWorkspace, replace_form_content: dict[str, str], replace_form: str
) -> None:
    lint_workspace("tox.toml", replace_form_content[replace_form])


def test_conditional_runner(tox_project: ToxProjectCreator, replace_form_content: dict[str, str]) -> None:
    result = tox_project({"tox.toml": replace_form_content["if"]}).run("c", "-k", "runner", "--format", "json")
    result.assert_success()
    assert json.loads(result.out)["env"] == {"py-pre": {"runner": "virtualenv"}, "py": {"runner": "virtualenv-pep-723"}}


@pytest.mark.parametrize(
    "value",
    [
        pytest.param('["a.txt"]', id="text"),
        pytest.param('{ replace = "posargs", default = ["a.txt", "b.txt"] }', id="posargs-for-setting"),
        pytest.param('[{ replace = "posargs", default = ["a.txt", "b.txt"], extend = true }]', id="extended-posargs"),
        pytest.param('[{ replace = "glob", pattern = "*.txt", extend = true }]', id="extended-glob"),
        pytest.param('[{ replace = "env", name = "FILE", default = "a.txt" }]', id="env"),
        pytest.param('[{ replace = "env", name = "FILE", default = "a.txt", extend = true }]', id="extended-env"),
        pytest.param('[{ replace = "ref", of = ["env", "x", "constraints"], extend = true }]', id="extended-ref"),
        pytest.param('[{ replace = "if", condition = "env.CI", then = "a.txt" }]', id="text-if"),
        pytest.param('[{ replace = "if", condition = "env.CI", then = ["a.txt"], extend = true }]', id="extended-if"),
        pytest.param(
            '[{ replace = "if", condition = "env.CI", then = { replace = "posargs" }, extend = true }]',
            id="posargs-in-extended-if",
        ),
    ],
)
def test_schema_tombi_lint_constraints(lint_workspace: LintWorkspace, value: str) -> None:
    lint_workspace("tox.toml", f"env_run_base.constraints = {value}\n")


@pytest.mark.parametrize(
    "value",
    [
        pytest.param('env_run_base.pip_pre = { replace = "env", name = "PRE" }', id="text-for-boolean"),
        pytest.param('env_run_base.extras = { replace = "env", name = "EXTRAS" }', id="text-for-list"),
        pytest.param(
            'env_run_base.extras = { replace = "glob", pattern = "*.txt" }', id="glob-without-extend-for-list"
        ),
        pytest.param(
            'env_run_base.description = { replace = "glob", pattern = "*.txt", extend = true }', id="list-for-string"
        ),
        pytest.param('env_run_base.description = { replace = "posargs" }', id="posargs-for-string"),
        pytest.param('env_run_base.commands = { replace = "posargs" }', id="posargs-for-commands"),
        pytest.param(
            'env_run_base.runner = { replace = "if", condition = "factor.pre", then = [] }', id="if-branch-type"
        ),
        pytest.param(
            'env_run_base.description = { replace = "ref", of = ["env_run_base", "x"], marker = "os_name == \'nt\'" }',
            id="marker",
        ),
        pytest.param(
            'env_run_base.description = { replace = "env", name = "DESCRIPTION", default = ["a"] }',
            id="list-default-for-env",
        ),
        pytest.param('env_run_base.set_env = { replace = "env", name = "ENV" }', id="env-for-set-env"),
        pytest.param('env_run_base.set_env = { replace = "glob", pattern = "*.env" }', id="glob-for-set-env"),
        pytest.param('env_run_base.set_env = ["A=1"]', id="string-list-for-set-env"),
        pytest.param('env_run_base.set_env = { X = { replace = "posargs" } }', id="posargs-for-set-env-value"),
        pytest.param(
            'env_run_base.set_env = [{ replace = "ref", env = "py", key = "set_env" }]',
            id="env-key-ref-in-set-env-list",
        ),
        pytest.param(
            'env_run_base.set_env = [{ replace = "ref", of = ["env", "py", "set_env"], marker = "os_name == \'nt\'" }]',
            id="marker-in-set-env-list",
        ),
        pytest.param(
            'env_run_base.set_env = [{ replace = "if", condition = "env.CI", then = "A=1" }]',
            id="text-if-in-set-env-list",
        ),
        pytest.param(
            'env_run_base.set_env = [{ replace = "if", condition = "env.CI", then = [{ A = "1" }] }]',
            id="list-if-without-extend-in-set-env-list",
        ),
        pytest.param(
            'env_run_base.set_env = [{ replace = "if", condition = "env.CI", then = { A = "1" }, extend = true }]',
            id="table-if-with-extend-in-set-env-list",
        ),
        pytest.param(
            dedent("""\
                [[env_run_base.set_env]]
                replace = "if"
                condition = "env.CI"
                then = { replace = "if", condition = "env.X", then = [], extend = true }"""),
            id="nested-if-extend-ignored-in-set-env-list",
        ),
        pytest.param(
            dedent("""\
                [env_run_base.set_env.FILES]
                replace = "env"
                name = "FILES"
                default = { replace = "posargs" }"""),
            id="posargs-env-default-in-set-env",
        ),
        pytest.param(
            dedent("""\
                [env_run_base.set_env.FILES]
                replace = "env"
                name = "FILES"
                default = { replace = "glob", pattern = "*.txt", marker = "os_name == 'nt'" }"""),
            id="marked-glob-env-default-in-set-env",
        ),
        pytest.param(
            dedent("""\
                [env_run_base.set_env.FILES]
                replace = "env"
                name = "FILES"
                default = { replace = "glob", pattern = "*.txt", extend = true, default = ["a.txt"] }"""),
            id="list-default-glob-env-default-in-set-env",
        ),
        pytest.param(
            dedent("""\
                [env_run_base.set_env.FILES]
                replace = "glob"
                pattern = "*.txt"
                default = { replace = "glob", pattern = "*.in", default = { replace = "posargs" } }"""),
            id="posargs-default-glob-glob-default-in-set-env",
        ),
        pytest.param(
            dedent("""\
                [env_run_base.set_env.FILES]
                replace = "glob"
                pattern = { replace = "posargs", default = ["*.txt"] }"""),
            id="posargs-glob-pattern-in-set-env",
        ),
        pytest.param(
            dedent("""\
                [env_run_base.set_env.FILES]
                replace = "env"
                name = "FILES"
                default = { replace = "if", condition = "env.CI", then = ["a.txt"] }"""),
            id="list-if-env-default-in-set-env",
        ),
        pytest.param(
            dedent("""\
                [env_run_base.set_env.PICKED]
                replace = "if"
                condition = "env.CI"
                then = ["a"]"""),
            id="list-if-in-set-env",
        ),
        pytest.param(
            dedent("""\
                [env_run_base.set_env.PICKED]
                marker = "os_name == 'nt'"
                value = { replace = "env", name = "PICKED", marker = "os_name == 'nt'" }"""),
            id="marker-in-marked-set-env-value",
        ),
        pytest.param(
            dedent("""\
                [env_run_base.set_env.ONLY_POSIX]
                replace = "if"
                condition = "env.CI"
                marker = "os_name == 'posix'"
                then = { value = "ci", marker = "os_name == 'posix'" }"""),
            id="marked-branch-in-marked-set-env-if",
        ),
        pytest.param(
            dedent("""\
                [env_run_base.set_env.GLOBBED]
                replace = "glob"
                pattern = "*.env"
                default = { replace = "posargs" }"""),
            id="posargs-glob-default-in-set-env",
        ),
        pytest.param(
            dedent("""\
                [env_run_base.set_env.GLOBBED]
                replace = "glob"
                pattern = "*.env"
                default = ["fallback.env"]"""),
            id="list-glob-default-in-set-env",
        ),
        pytest.param('env_run_base.description = { replace = "glob", pattern = ["*.txt"] }', id="list-glob-pattern"),
        pytest.param(
            'env_run_base.description = { replace = "env", name = "D", '
            'default = { replace = "env", name = "F", marker = "" } }',
            id="marker-in-text-value",
        ),
        pytest.param(
            'env_run_base.description = { replace = "env", name = "D", '
            'default = { replace = "glob", pattern = "*", extend = true } }',
            id="list-glob-in-text-value",
        ),
        pytest.param('env_run_base.constraints = [["a.txt"]]', id="nested-list-in-constraints"),
        pytest.param(
            'env_run_base.constraints = [{ replace = "posargs", default = ["a.txt", "b.txt"] }]',
            id="posargs-without-extend-in-constraints",
        ),
        pytest.param(
            'env_run_base.constraints = [{ replace = "if", condition = "env.CI", then = ["a.txt"] }]',
            id="list-if-without-extend-in-constraints",
        ),
        pytest.param(
            'env_run_base.constraints = [{ replace = "env", name = "FILE", marker = "os_name == \'nt\'" }]',
            id="marker-in-constraints",
        ),
        pytest.param(
            'env_run_base.constraints = [{ replace = "posargs", extend = true, marker = "os_name == \'nt\'" }]',
            id="marker-with-extend-in-constraints",
        ),
        pytest.param('labels = { ci = { replace = "env", name = "CI_ENVS" } }', id="text-for-label"),
    ],
)
def test_schema_tombi_lint_rejects_replacement_of_wrong_type(lint_workspace: LintWorkspace, value: str) -> None:
    lint_workspace("tox.toml", f"{value}\n", returncode=1)
