from __future__ import annotations

import sys
import textwrap
from string import Template
from typing import TYPE_CHECKING, Final, Protocol

import pytest

from tox.config.loader.str_convert import StrConvert
from tox.config.types import Command
from tox.plugin import impl
from tox.pytest import register_inline_plugin

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tox.config.sets import ConfigSet
    from tox.pytest import ToxProject, ToxProjectCreator, ToxRunOutcome
    from tox.session.state import State


def test_config_in_toml_core(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": """
    env_list = [ "A", "B"]

    [env_run_base]
    description = "Do magical things"
    commands = [
        ["python", "--version"],
        ["python", "-c", "import sys; print(sys.executable)"]
    ]
    """
    })

    outcome = project.run("c", "--core")
    outcome.assert_success()
    assert "# Exception: " not in outcome.out, outcome.out
    assert "# !!! unused: " not in outcome.out, outcome.out


def test_config_in_toml_non_default(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": """
    [env.C]
    description = "Do magical things in C"
    commands = [
        ["python", "--version"]
    ]
    """
    })

    outcome = project.run("c", "-e", "C", "--core")
    outcome.assert_success()
    assert "# Exception: " not in outcome.out, outcome.out
    assert "# !!! unused: " not in outcome.out, outcome.out


def test_config_in_toml_extra(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": """
    [env_run_base]
    description = "Do magical things"
    commands = [
        ["python", "--version"]
    ]
    """
    })

    outcome = project.run("c", "-e", ".".join(str(i) for i in sys.version_info[0:2]))
    outcome.assert_success()
    assert "# Exception: " not in outcome.out, outcome.out
    assert "# !!! unused: " not in outcome.out, outcome.out


@pytest.fixture(
    params=[
        pytest.param(("tox.toml", ""), id="tox.toml"),
        pytest.param(("pyproject.toml", "tool.tox."), id="pyproject.toml"),
    ]
)
def toml_project(request: pytest.FixtureRequest, tox_project: ToxProjectCreator) -> _TomlProjectCreator:
    filename, prefix = request.param

    def create(content: str) -> ToxProject:
        return tox_project({filename: Template(content).substitute(prefix=prefix)})

    return create


class _TomlProjectCreator(Protocol):
    def __call__(self, content: str) -> ToxProject: ...


def test_config_in_toml_replace_default(toml_project: _TomlProjectCreator) -> None:
    outcome = toml_project('[${prefix}env_run_base]\ndescription = "{missing:miss}"').run("c", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:py]\ndescription = miss\n", "")


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("{}", id="empty-braces"),
        pytest.param("{print(1)}", id="function-call"),
        pytest.param("{'tool': 'tox'}", id="dict-literal"),
        pytest.param("{'url': 'https://example.com'}", id="url"),
        pytest.param("{'at': '12:30'}", id="time"),
    ],
)
def test_config_in_toml_keep_braces_of_non_reference(toml_project: _TomlProjectCreator, text: str) -> None:
    project: Final[ToxProject] = toml_project(f'[${{prefix}}env_run_base]\ncommands = [["python", "-c", "x {text} y"]]')
    outcome: Final[ToxRunOutcome] = project.run("c", "-k", "commands")
    outcome.assert_success()
    assert outcome.out.startswith("[testenv:py]\ncommands = ")
    assert StrConvert.to_command(outcome.out.partition("commands = ")[2].strip()).args == [
        "python",
        "-c",
        f"x {text} y",
    ]


def test_config_in_toml_keep_braces_around_posargs_naming_a_key(toml_project: _TomlProjectCreator) -> None:
    outcome: Final[ToxRunOutcome] = toml_project(
        '[${prefix}env_run_base]\nset_env = { SECRET = "s3cr3t" }\n'
        'commands = [["python", "-c", \'x {"text": "{posargs}"} y\']]'
    ).run("c", "-k", "commands", "--", "set_env:x")
    outcome.assert_success()
    assert outcome.env_conf("py")["commands"] == [Command(args=["python", "-c", 'x {"text": "set_env:x"} y'])]


def test_config_in_toml_replace_env_name_via_env(toml_project: _TomlProjectCreator) -> None:
    project = toml_project('[${prefix}env_run_base]\ndescription = "Magic in {env:MAGICAL:{env_name}}"')
    outcome = project.run("c", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:py]\ndescription = Magic in py\n", "")


def test_config_in_toml_replace_env_name_via_env_set(
    toml_project: _TomlProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MAGICAL", "YEAH")
    project = toml_project('[${prefix}env_run_base]\ndescription = "Magic in {env:MAGICAL:{env_name}}"')
    outcome = project.run("c", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:py]\ndescription = Magic in YEAH\n", "")


def test_config_in_toml_replace_from_env_section_absolute(toml_project: _TomlProjectCreator) -> None:
    project = toml_project(
        """
        [${prefix}env.A]
        description = "a"
        [${prefix}env.B]
        description = "{[${prefix}env.A]env_name}"
        """
    )
    outcome = project.run("c", "-e", "B", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:B]\ndescription = A\n", "")


@pytest.mark.parametrize(
    ("table", "extra"),
    [
        pytest.param("extra", "", id="extra"),
        pytest.param("envvars", "", id="envvars"),
        pytest.param("environment", "", id="environment"),
        pytest.param("env_base.T", 'factors = [["x"]]', id="env-base"),
        pytest.param("env_run_base", "", id="env-run-base"),
        pytest.param("env_pkg_base", "", id="env-pkg-base"),
    ],
)
def test_config_in_toml_replace_from_section_absolute(
    toml_project: _TomlProjectCreator, table: str, extra: str
) -> None:
    project = toml_project(
        f"""
        [${{prefix}}{table}]
        value = "{{env_name}}"
        {extra}
        [${{prefix}}env.B]
        description = "{{[${{prefix}}{table}]value}}"
        """
    )
    outcome = project.run("c", "-e", "B", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:B]\ndescription = B\n", "")


def test_config_in_toml_replace_from_template_uses_only_its_keys(toml_project: _TomlProjectCreator) -> None:
    project = toml_project(
        """
        [${prefix}env_run_base]
        description = "inherited"
        [${prefix}env_base.T]
        factors = [["x"]]
        [${prefix}env.B]
        description = "{[${prefix}env_base.T]description:default}"
        """
    )
    outcome = project.run("c", "-e", "B", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:B]\ndescription = default\n", "")


def test_config_in_toml_replace_from_bare_env_table_uses_default(toml_project: _TomlProjectCreator) -> None:
    project = toml_project('[${prefix}env.B]\ndescription = "{[${prefix}env]B:d}"')
    outcome = project.run("c", "-e", "B", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:B]\ndescription = d\n", "")


@pytest.mark.parametrize("filename", ["tox.toml", "pyproject.toml"])
@pytest.mark.parametrize(
    ("factor", "env_name", "expected"),
    [
        pytest.param('{ ecosystem = ["oci", "python"] }', "oci", "oci", id="first-value"),
        pytest.param('{ ecosystem = ["oci", "python"] }', "python", "python", id="second-value"),
        pytest.param('{ ecosystem = ["oci", "python"] }', "lint", "", id="no-match"),
        pytest.param('{ ecosystem = { values = ["oci", "python"], default = "oci" } }', "lint", "oci", id="default"),
        pytest.param(
            '{ ecosystem = { values = ["oci", "python"], default = "oci" } }',
            "python",
            "python",
            id="match-over-default",
        ),
        pytest.param(
            '{ ecosystem = { prefix = "py", start = 312, stop = 313 } }', "py313", "py313", id="labeled-range"
        ),
        pytest.param(
            '{ ecosystem = { prefix = "py", start = 312, stop = 313, default = "py312" } }',
            "lint",
            "py312",
            id="range-default",
        ),
        pytest.param('{ prefix = "py", start = 312, stop = 313 }', "py313", "", id="unlabeled-range"),
    ],
)
def test_config_in_toml_env_list_bare_factor(
    tox_project: ToxProjectCreator, filename: str, factor: str, env_name: str, expected: str
) -> None:
    prefix, header = {"pyproject.toml": ("tool.tox.", "[tool.tox]"), "tox.toml": ("", "")}[filename]
    project: Final[ToxProject] = tox_project({
        filename: f"""
            {header}
            env_list = [{factor}]
            [{prefix}env_run_base]
            description = "{{factor:ecosystem}}"
            [{prefix}env.lint]
        """,
    })
    outcome: Final[ToxRunOutcome] = project.run("c", "-e", env_name, "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(f"[testenv:{env_name}]\ndescription = {expected}\n", "")


def test_config_in_toml_env_list_keyed_factor_description(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            env_list = [
                { product = [["sync"], {ecosystem = ["oci", "python"]}, {target = ["pw", "tt"]}] },
            ]

            [env_run_base]
            package = "skip"
            description = "Sync {factor:ecosystem} to {factor:target}"
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    outcome = project.run("c", "-e", "sync-oci-pw", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:sync-oci-pw]\ndescription = Sync oci to pw\n", "")
    outcome = project.run("c", "-e", "sync-python-tt", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:sync-python-tt]\ndescription = Sync python to tt\n", "")


def test_config_in_toml_env_list_keyed_factor_sharing_a_value(tox_project: ToxProjectCreator) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.toml": textwrap.dedent("""\
            env_list = [{ product = [["compat"], { client = ["v1", "v2"] }, { server = ["v1", "v2"] }] }]

            [env_run_base]
            description = "client {factor:client}, server {factor:server}, {factor:0}"
        """),
    })
    outcome: Final[ToxRunOutcome] = project.run("c", "-e", "compat-v1-v2,compat-v2-v1", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(
        "[testenv:compat-v1-v2]\ndescription = client v1, server v2, compat\n\n"
        "[testenv:compat-v2-v1]\ndescription = client v2, server v1, compat\n",
        "",
    )


def test_config_in_toml_override_env_without_own_table(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_run_base]
            description = "base"
        """),
    })
    outcome = project.run("c", "-e", "py", "-k", "description", "-x", "env.py.description=override")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:py]\ndescription = override\n", "")


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        pytest.param("tox.toml", '[env_run_base]\ndescription = "BOM"\n', id="tox.toml"),
        pytest.param("pyproject.toml", '[tool.tox.env_run_base]\ndescription = "BOM"\n', id="pyproject.toml"),
    ],
)
def test_config_in_toml_with_utf8_bom(filename: str, content: str, tox_project: ToxProjectCreator) -> None:
    project = tox_project({filename: content})
    toml_file = project.path / filename
    toml_file.write_bytes(b"\xef\xbb\xbf" + toml_file.read_bytes())
    outcome = project.run("c", "-e", "py", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:py]\ndescription = BOM\n", "")


@pytest.mark.parametrize("filename", ["tox.toml", "pyproject.toml"])
def test_config_in_toml_env_list_multiple_products_positional_labels(
    tox_project: ToxProjectCreator, filename: str
) -> None:
    prefix, header = {"pyproject.toml": ("tool.tox.", "[tool.tox]"), "tox.toml": ("", "")}[filename]
    project: Final[ToxProject] = tox_project({
        filename: textwrap.dedent(f"""\
            {header}
            env_list = [
                {{ product = [["oci", "python"], ["pw", "tt"], ["debug", "release"]] }},
                {{ product = [["api", "web"], ["debug", "release"]] }},
            ]

            [{prefix}env_run_base]
            description = "{{factor:0}} {{factor:1}} {{factor:2:none}}"

            [{prefix}env.oci-pw]
        """),
    })
    outcome: Final[ToxRunOutcome] = project.run("c", "-e", "oci-pw-debug,api-debug,oci-pw", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(
        "[testenv:oci-pw-debug]\ndescription = oci pw debug\n\n"
        "[testenv:api-debug]\ndescription = api debug none\n\n"
        "[testenv:oci-pw]\ndescription = oci pw none\n",
        "",
    )


def test_config_in_toml_env_list_multiple_products_named_labels(tox_project: ToxProjectCreator) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.toml": textwrap.dedent("""\
            env_list = [
                { product = [{ py = ["py311", "py312"] }, { django = ["django42"] }] },
                { product = [{ py = ["py313", "py314"] }, { django = ["django52"] }] },
            ]

            [env_run_base]
            description = "{factor:0:none} ({factor:py}) on {factor:1:none} ({factor:django})"
        """),
    })
    outcome: Final[ToxRunOutcome] = project.run(
        "c", "-e", "py311-django42,py313-django52,py311-django52", "-k", "description"
    )
    outcome.assert_success()
    outcome.assert_out_err(
        "[testenv:py311-django42]\ndescription = py311 (py311) on django42 (django42)\n\n"
        "[testenv:py313-django52]\ndescription = py313 (py313) on django52 (django52)\n\n"
        "[testenv:py311-django52]\ndescription = py311 (py311) on django52 (django52)\n",
        "",
    )


def test_config_in_toml_env_list_outside_env_positional_default_and_override(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.toml": textwrap.dedent("""\
            env_list = [
                { product = [{ prefix = "py", start = 311, stop = 312, default = "py312" }, ["django42"]] },
            ]

            [env_run_base]
            description = "0={factor:0} 1={factor:1:none}"

            [env.lint]
            [env.py311-django42-cov]
        """),
    })
    outcome: Final[ToxRunOutcome] = project.run("c", "-e", "lint,py311-django42-cov", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(
        "[testenv:lint]\ndescription = 0=py312 1=none\n\n"
        "[testenv:py311-django42-cov]\ndescription = 0=py311 1=django42\n",
        "",
    )

    monkeypatch.setenv("TOX_FACTOR_0", "ZERO")
    override: Final[ToxRunOutcome] = project.run("c", "-e", "lint", "-k", "description")
    override.assert_success()
    override.assert_out_err("[testenv:lint]\ndescription = 0=ZERO 1=none\n", "")


@pytest.mark.parametrize(
    "env_list",
    [
        pytest.param(
            '{ product = [{ py = { values = ["py311", "py312"], default = "py312" } }, ["django42"]] },'
            ' { py = ["py313"] }',
            id="product-then-bare",
        ),
        pytest.param(
            '{ py = ["py313"] },'
            ' { product = [{ py = { values = ["py311", "py312"], default = "py312" } }, ["django42"]] }',
            id="bare-then-product",
        ),
    ],
)
def test_config_in_toml_env_list_product_and_bare_labeled_dict_share_label(
    tox_project: ToxProjectCreator, env_list: str
) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.toml": textwrap.dedent(f"""\
            env_list = [{env_list}]

            [env_run_base]
            description = "Python {{factor:py}}"

            [env.lint]
        """),
    })
    outcome: Final[ToxRunOutcome] = project.run("c", "-e", "py311-django42,py313,lint", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(
        "[testenv:py311-django42]\ndescription = Python py311\n\n"
        "[testenv:py313]\ndescription = Python py313\n\n"
        "[testenv:lint]\ndescription = Python py312\n",
        "",
    )


def test_config_in_toml_env_list_duplicate_precedence_last_wins(tox_project: ToxProjectCreator) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.toml": textwrap.dedent("""\
            env_list = [
                { product = [{ first = { values = ["a"], default = "a" } }, { second = ["b-c"] }] },
                { product = [{ first = { values = ["a-b"], default = "a-b" } }, { second = ["c"] }] },
            ]

            [env_run_base]
            description = "0={factor:0} 1={factor:1:none} first={factor:first} second={factor:second:none}"

            [env.lint]
        """),
    })
    outcome: Final[ToxRunOutcome] = project.run("c", "-e", "a-b-c,lint", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(
        "[testenv:a-b-c]\ndescription = 0=a-b 1=c first=a-b second=c\n\n"
        "[testenv:lint]\ndescription = 0=a-b 1=none first=a-b second=none\n",
        "",
    )


@pytest.mark.parametrize(
    ("exclude", "expected"),
    [pytest.param("[]", "a-b", id="included"), pytest.param('["a-b-c"]', "a", id="excluded")],
)
def test_env_list_repeated_label_outside_product(tox_project: ToxProjectCreator, exclude: str, expected: str) -> None:
    merged_env_values: Final[ToxProject] = tox_project({
        "tox.toml": textwrap.dedent("""\
            env_list = [
                { product = [{ first = ["a"] }, { second = ["b-c"] }] },
                { product = [{ first = ["a-b"] }, { third = ["c"] }], exclude = EXCLUDE },
                { product = [["a-b"], ["c"]] },
            ]

            [env_run_base]
            description = "0={factor:0} 1={factor:1} first={factor:first}"
        """).replace("EXCLUDE", exclude),
    })
    merged_outcome: Final[ToxRunOutcome] = merged_env_values.run("c", "-e", "a-b-c", "-k", "description")
    merged_outcome.assert_success()
    merged_outcome.assert_out_err(f"[testenv:a-b-c]\ndescription = 0=a-b 1=c first={expected}\n", "")


@pytest.mark.parametrize(
    "products",
    [
        pytest.param(
            "{ product = [] },"
            ' { product = [{ first = ["a", "b"] }, { second = ["1", "2"] }], exclude = ["b-2"] },'
            ' { product = [{ first = ["b-2"] }] }',
            id="exclude-then-owner",
        ),
        pytest.param(
            '{ product = [{ first = ["b-2"] }] },'
            ' { product = [{ first = ["a", "b"] }, { second = ["1", "2"] }], exclude = ["b-2"] }',
            id="owner-then-exclude",
        ),
    ],
)
def test_config_in_toml_env_list_product_exclude_does_not_steal_labels(
    tox_project: ToxProjectCreator, products: str
) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.toml": textwrap.dedent(f"""\
            env_list = [{products}]

            [env_run_base]
            description = "0={{factor:0}} 1={{factor:1:none}} first={{factor:first}}"
        """),
    })
    outcome: Final[ToxRunOutcome] = project.run("c", "-e", "a-1,b-2", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(
        "[testenv:a-1]\ndescription = 0=a 1=1 first=a\n\n[testenv:b-2]\ndescription = 0=b-2 1=none first=b-2\n",
        "",
    )


def test_config_in_toml_env_list_product_excluded_env_preserves_factors_when_selected(
    tox_project: ToxProjectCreator,
) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.toml": textwrap.dedent("""\
            env_list = [
                { product = [{ source = ["a", "b"] }, { target = ["a", "b"] }], exclude = ["b-a"] },
                { product = [["b"], ["a"]], exclude = ["b-a"] },
                { source = ["c"] },
            ]

            [env_run_base]
            description = "0={factor:0} 1={factor:1} src={factor:source} dst={factor:target}"
        """),
    })
    outcome: Final[ToxRunOutcome] = project.run("c", "-e", "b-a", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:b-a]\ndescription = 0=b 1=a src=b dst=a\n", "")


def test_config_in_toml_env_list_product_exclude_ref_substitution(tox_project: ToxProjectCreator) -> None:
    skip_ref = '{ replace = "ref", of = ["vars", "skip"] }'
    overlapping: Final[ToxProject] = tox_project({
        "tox.toml": textwrap.dedent(f"""\
            env_list = [
                {{ product = [{{ first = ["b-2"] }}] }},
                {{ product = [{{ first = ["a", "b"] }}, {{ second = ["1", "2"] }}], exclude = {skip_ref} }},
            ]

            [vars]
            skip = ["b-2"]

            [env_run_base]
            description = "0={{factor:0}} 1={{factor:1:none}} first={{factor:first}}"
        """),
    })
    overlapping_outcome: Final[ToxRunOutcome] = overlapping.run("c", "-e", "a-1,b-2", "-k", "description")
    overlapping_outcome.assert_success()
    overlapping_outcome.assert_out_err(
        "[testenv:a-1]\ndescription = 0=a 1=1 first=a\n\n[testenv:b-2]\ndescription = 0=b-2 1=none first=b-2\n",
        "",
    )


@pytest.mark.parametrize(
    ("exclude", "expected"),
    [
        pytest.param("false", "failed to load core.env_list: product exclude must be a list, got bool", id="bool"),
        pytest.param(
            "[1]", "failed to load core.env_list: product exclude items must be strings, got int", id="int-item"
        ),
    ],
)
def test_config_in_toml_env_list_product_exclude_invalid_keeps_error_context(
    tox_project: ToxProjectCreator, exclude: str, expected: str
) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.toml": f'env_list = [{{ product = [["a"]], exclude = {exclude} }}]\n[env_run_base]\npackage = "skip"\n',
    })
    outcome: Final[ToxRunOutcome] = project.run("l")
    outcome.assert_failed(code=-2)
    outcome.assert_out_err(f"ROOT: HandledError| {expected}\n", "")


def test_config_in_toml_env_list_product_exclude_defers_to_provisioning(tox_project: ToxProjectCreator) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.toml": textwrap.dedent("""\
            requires = ["tox>=999"]
            env_list = [
                { product = [["a"]], exclude = { mode = "future" } },
            ]
        """),
    })
    outcome: Final[ToxRunOutcome] = project.run("l", "--no-provision")
    outcome.assert_failed(code=-2)
    assert "is missing [requires (has)]: tox>=999" in outcome.out


def test_config_in_toml_env_list_multiple_products_shared_values_by_position(tox_project: ToxProjectCreator) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.toml": textwrap.dedent("""\
            env_list = [
                { product = [{ source = ["py312", "py313"] }, { target = ["py312", "py313"] }] },
                { product = [{ source = ["py314"] }, { target = ["py314"] }] },
            ]

            [env_run_base]
            description = "{factor:source} -> {factor:target}"
        """),
    })
    outcome: Final[ToxRunOutcome] = project.run("c", "-e", "py313-py312,py314-py314", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(
        "[testenv:py313-py312]\ndescription = py313 -> py312\n\n[testenv:py314-py314]\ndescription = py314 -> py314\n",
        "",
    )


def test_env_list_and_env_base_share_named_labels(tox_project: ToxProjectCreator) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.toml": textwrap.dedent("""\
            env_list = [
                { product = [["web"], { stack = ["oci", "python"] }] },
            ]

            [env_base.task]
            factors = [["oci", "python"], { django = { values = ["django42", "django50"], default = "django50" } }]
            description = "0={factor:0} 1={factor:1:none} 2={factor:2:none} stack={factor:stack} django={factor:django}"

            [env_run_base]
            description = "0={factor:0} 1={factor:1:none} stack={factor:stack} django={factor:django}"
        """),
    })
    outcome: Final[ToxRunOutcome] = project.run("c", "-e", "task-oci-django42,web-oci", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(
        "[testenv:task-oci-django42]\ndescription = 0=oci 1=django42 2=none stack=oci django=django42\n\n"
        "[testenv:web-oci]\ndescription = 0=web 1=oci stack=oci django=django50\n",
        "",
    )


def test_env_list_positions_stay_out_of_shorter_base(tox_project: ToxProjectCreator) -> None:
    narrow: Final[ToxProject] = tox_project({
        "tox.toml": textwrap.dedent("""\
            env_list = [
                { product = [["web"], { stack = ["oci", "python"] }] },
            ]

            [env_base.task]
            factors = [["oci", "python"]]
            description = "0={factor:0} 1={factor:1:none} stack={factor:stack}"
        """),
    })
    narrow_outcome: Final[ToxRunOutcome] = narrow.run("c", "-e", "task-oci", "-k", "description")
    narrow_outcome.assert_success()
    narrow_outcome.assert_out_err("[testenv:task-oci]\ndescription = 0=oci 1=none stack=oci\n", "")


def test_envlist_alias_resolves_product_reference(tox_project: ToxProjectCreator) -> None:
    outcome: Final[ToxRunOutcome] = tox_project({
        "tox.toml": """
            envlist = [{ product = [{ replace = "ref", of = ["vars", "group"] }, ["ci"]] }]

            [vars]
            group = ["py311", "py312"]

            [env_run_base]
            description = "{factor:0} {factor:1}"
        """,
    }).run("c", "-e", "py311-ci", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:py311-ci]\ndescription = py311 ci\n", "")


@pytest.mark.parametrize(
    ("env_list", "env_name", "description_template", "expected"),
    [
        pytest.param(
            '[{ product = [{ replace = "ref", of = ["vars", "group"] }, ["ci"]] }]',
            "py311-ci",
            "{factor:0} {factor:1}",
            "py311 ci",
            id="product-ref-group",
        ),
        pytest.param(
            '[{ product = [{ py = { replace = "ref", of = ["vars", "group"] } }, ["ci"]] }]',
            "py312-ci",
            "{factor:py} {factor:1}",
            "py312 ci",
            id="product-labeled-ref",
        ),
        pytest.param(
            '[{ product = [{ py = { values = { replace = "ref", of = ["vars", "group"] }, '
            'default = "py312" } }, ["ci"]] }]',
            "other",
            "{factor:py}",
            "py312",
            id="product-labeled-values-ref",
        ),
        pytest.param(
            '[{ product = [{ prefix = "py3", start = { replace = "ref", of = ["vars", "min_py"] }, '
            'stop = 12 }, ["ci"]] }]',
            "py311-ci",
            "{factor:0} {factor:1}",
            "py311 ci",
            id="product-range-bound-ref",
        ),
        pytest.param(
            '[{ product = [["py311"], { replace = "ref", of = ["vars", "extra_groups"], extend = true }] }]',
            "py311-ci",
            "{factor:0} {factor:1}",
            "py311 ci",
            id="product-extend-ref",
        ),
        pytest.param(
            '[{ product = [{ replace = "if", condition = "env.CI", '
            'then = ["py311", "py312"], else = ["py312"] }, ["ci"]] }]',
            "py311-ci",
            "{factor:0} {factor:1}",
            "py311 ci",
            id="product-if-group",
        ),
        pytest.param(
            '[{ product = [["py311", { replace = "env", name = "EXTRA_PY" }], ["ci"]] }]',
            "py312-ci",
            "{factor:0} {factor:1}",
            "py312 ci",
            id="product-list-item-env",
        ),
        pytest.param(
            '[{ product = [{ replace = "posargs", default = ["py311", "py312"] }, ["ci"]] }]',
            "py311-ci",
            "{factor:0} {factor:1}",
            "py311 ci",
            id="product-posargs-default",
        ),
        pytest.param(
            '[{ py = { replace = "ref", of = ["vars", "group"] } }]',
            "py311",
            "{factor:py}",
            "py311",
            id="bare-labeled-ref",
        ),
        pytest.param(
            '[{ py = { values = ["py311", "py312"], default = { replace = "env", name = "EXTRA_PY" } } }]',
            "other",
            "{factor:py}",
            "py312",
            id="bare-labeled-default-replace-env",
        ),
        pytest.param(
            '[{ py = { values = ["py311", "{env:EXTRA_PY}"], default = "py312" } }]',
            "other",
            "{factor:py}",
            "py312",
            id="string-sub-values-with-default",
        ),
        pytest.param(
            '[{ py = { values = ["py311", "py312"], default = "{env:EXTRA_PY}" } }]',
            "other",
            "{factor:py}",
            "py312",
            id="string-sub-default",
        ),
        pytest.param(
            '[{ py = { prefix = "{env:PY_PREFIX}", start = 11, stop = 12, default = "py312" } }]',
            "other",
            "{factor:py}",
            "py312",
            id="string-sub-range-prefix-with-default",
        ),
        pytest.param(
            '[{ py = { values = ["{unknown}"], default = "{unknown}" } }]',
            "other",
            "{factor:py}",
            "{unknown}",
            id="unchanged-brace-string-keeps-label",
        ),
        pytest.param(
            '[{ replace = ["py311", "py312"] }]',
            "py311",
            "{factor:replace}",
            "py311",
            id="replace-named-factor-label",
        ),
    ],
)
def test_env_list_substitutions_resolve_factor_labels(
    tox_project: ToxProjectCreator,
    monkeypatch: pytest.MonkeyPatch,
    env_list: str,
    env_name: str,
    description_template: str,
    expected: str,
) -> None:
    monkeypatch.setenv("CI", "1")
    monkeypatch.setenv("EXTRA_PY", "py312")
    monkeypatch.setenv("PY_PREFIX", "py3")
    outcome: Final[ToxRunOutcome] = tox_project({
        "tox.toml": textwrap.dedent(f"""\
            env_list = {env_list}

            [vars]
            group = ["py311", "py312"]
            min_py = 11
            extra_groups = [["ci"]]

            [env_run_base]
            package = "skip"
            description = "{description_template}"

            [env.other]
        """),
    }).run("c", "-e", env_name, "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(f"[testenv:{env_name}]\ndescription = {expected}\n", "")


def test_pyproject_env_list_product_ref_resolves_factor_labels(tox_project: ToxProjectCreator) -> None:
    outcome: Final[ToxRunOutcome] = tox_project({
        "pyproject.toml": textwrap.dedent("""\
            [tool.tox]
            env_list = [
                { product = [{ py = { replace = "ref", of = ["tool", "tox", "vars", "group"] } }, ["ci"]] },
            ]

            [tool.tox.vars]
            group = ["py311", "py312"]

            [tool.tox.env_run_base]
            package = "skip"
            description = "{factor:py} {factor:1}"
        """),
    }).run("c", "-e", "py311-ci", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:py311-ci]\ndescription = py311 ci\n", "")


@pytest.mark.parametrize(
    ("env_list", "expected"),
    [
        pytest.param(
            '[{ product = [{ py = { replace = "ref", of = ["vars", "bad"] } }] }]',
            "failed to load core.env_list: labeled factor group 'py' list items must be strings, got int",
            id="ref-to-non-string-items",
        ),
        pytest.param(
            '[{ py = { values = ["py311", "py312"], default = "{env:BAD_DEFAULT:nope}" } }]',
            "failed to load core.env_list: factor group 'default' 'nope' is not one of its factors: py311, py312",
            id="substituted-invalid-default",
        ),
        pytest.param(
            '[{ py = { values = ["{unknown}"], default = "nope" } }]',
            "failed to load core.env_list: factor group 'default' 'nope' is not one of its factors: {unknown}",
            id="unchanged-brace-invalid-default",
        ),
        pytest.param(
            '[{ replace = "posargs" }]',
            "failed to load core.env_list: env_list items must be strings, product dicts, range dicts, "
            "or labeled dicts, got list",
            id="single-key-posargs",
        ),
    ],
)
def test_env_list_invalid_after_substitution_reports_handled_error(
    tox_project: ToxProjectCreator,
    monkeypatch: pytest.MonkeyPatch,
    env_list: str,
    expected: str,
) -> None:
    monkeypatch.delenv("BAD_DEFAULT", raising=False)
    outcome: Final[ToxRunOutcome] = tox_project({
        "tox.toml": textwrap.dedent(f"""\
            env_list = {env_list}

            [vars]
            bad = [42]

            [env_run_base]
            package = "skip"
        """),
    }).run("l")
    outcome.assert_failed(code=-2)
    outcome.assert_out_err(f"ROOT: HandledError| {expected}\n", "")


def test_env_list_early_env_read_preserves_raw_labels_with_string_substitution(
    tox_project: ToxProjectCreator,
    mocker: MockerFixture,
) -> None:
    @impl
    def tox_add_core_config(
        core_conf: ConfigSet,  # ruff:ignore[unused-function-parameter]  # interface signature
        state: State,
    ) -> None:
        env_conf = state.conf.get_env("a1-ci")
        env_conf.add_config("tag", str, "", "tag")
        _ = env_conf["tag"]

    register_inline_plugin(mocker, tox_add_core_config)
    outcome: Final[ToxRunOutcome] = tox_project({
        "tox.toml": textwrap.dedent("""\
            env_list = [
                { product = [{ v = ["a1", "{env:Q:a2}"] }, ["ci"]] },
            ]

            [env_run_base]
            package = "skip"

            [env.a1-ci]
            tag = "T[{factor:v}|{factor:0}]"
            description = "{tag}"
        """),
    }).run("c", "-e", "a1-ci", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:a1-ci]\ndescription = T[a1|a1]\n", "")
