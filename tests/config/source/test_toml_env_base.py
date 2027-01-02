from __future__ import annotations

import textwrap
from typing import TYPE_CHECKING, Final

import pytest

if TYPE_CHECKING:
    from tox.pytest import ToxProjectCreator, ToxRunOutcome


@pytest.mark.parametrize(
    ("tox_toml", "expected"),
    [
        pytest.param(
            """\
            [env_base.task]
            factors = ["x", "y"]
            package = "skip"
            commands = [["python", "-c", "print('ok')"]]
            """,
            ["task-x", "task-y"],
            id="simple-factors",
        ),
        pytest.param(
            """\
            [env_base.task]
            factors = [["a", "b"], ["x", "y"]]
            package = "skip"
            commands = [["python", "-c", "print('ok')"]]
            """,
            ["task-a-x", "task-a-y", "task-b-x", "task-b-y"],
            id="cartesian-product",
        ),
        pytest.param(
            """\
            [env_base.task]
            factors = [{"prefix" = "py3", "start" = 12, "stop" = 13}]
            package = "skip"
            commands = [["python", "-c", "print('ok')"]]
            """,
            ["task-py312", "task-py313"],
            id="range-factors",
        ),
        pytest.param(
            """\
            [env_base.lib]
            factors = ["a"]
            package = "skip"
            commands = [["python", "-c", "print('lib')"]]

            [env_base.app]
            factors = ["x"]
            package = "skip"
            commands = [["python", "-c", "print('app')"]]
            """,
            ["lib-a", "app-x"],
            id="multiple-entries",
        ),
        pytest.param(
            """\
            [env_base.test]
            factors = [["3.13", "3.14"]]
            deps = ["pytest>=8"]
            package = "skip"
            commands = [["python", "-c", "print('ok')"]]
            """,
            ["test-3.13", "test-3.14"],
            id="doc-getting-started-scaling",
        ),
        pytest.param(
            """\
            [env_base.build]
            factors = [["py312", "py313"], ["x86", "x64"]]
            package = "skip"
            env_dir = {replace = "if", condition = "factor.x86", then = ".venv-x86", else = ".venv-x64"}
            commands = [["python", "-c", "print('ok')"]]
            """,
            ["build-py312-x86", "build-py312-x64", "build-py313-x86", "build-py313-x64"],
            id="doc-reference-generative",
        ),
        pytest.param(
            """\
            [env_base.django]
            factors = [["py312", "py313"], ["django42", "django50"]]
            package = "skip"
            deps = [
                "pytest",
                {replace = "if", condition = "factor.django42", then = ["Django>=4.2,<4.3"]},
                {replace = "if", condition = "factor.django50", then = ["Django>=5.0,<5.1"]},
            ]
            commands = [["python", "-c", "print('ok')"]]
            """,
            ["django-py312-django42", "django-py312-django50", "django-py313-django42", "django-py313-django50"],
            id="doc-reference-django-matrix",
        ),
        pytest.param(
            """\
            [env_base.django]
            factors = [
                {"prefix" = "py3", "start" = 13, "stop" = 14},
                ["django42", "django50"],
            ]
            package = "skip"
            deps = [
                "pytest",
                {replace = "if", condition = "factor.django42", then = ["Django>=4.2,<4.3"]},
                {replace = "if", condition = "factor.django50", then = ["Django>=5.0,<5.1"]},
            ]
            commands = [["pytest"]]
            """,
            ["django-py313-django42", "django-py313-django50", "django-py314-django42", "django-py314-django50"],
            id="doc-howto-matrix",
        ),
        pytest.param(
            """\
            [env_base.py311-venv]
            factors = [["x86", "x64"]]
            package = "skip"
            base_python = {replace = "if", condition = "factor.x86", then = "python3.11-32", else = "python3.11-64"}
            env_dir = {replace = "if", condition = "factor.x86", then = ".venv-x86", else = ".venv-x64"}
            commands = [["python", "-c", "print('ok')"]]
            """,
            ["py311-venv-x86", "py311-venv-x64"],
            id="doc-reference-generative-section-names",
        ),
        pytest.param(
            """\
            [env_base.django]
            factors = [["a", "b"], {"prefix" = "py3", "start" = 12, "stop" = 13}]
            package = "skip"
            commands = [["python", "-c", "print('ok')"]]
            """,
            ["django-a-py312", "django-a-py313", "django-b-py312", "django-b-py313"],
            id="cartesian-with-range",
        ),
        pytest.param(
            """\
            [env_base.task]
            factors = [{py_version = {prefix = "py3", start = 12, stop = 14}}]
            package = "skip"
            commands = [["python", "-c", "print('ok')"]]
            """,
            ["task-py312", "task-py313", "task-py314"],
            id="labeled-range-factor-group",
        ),
    ],
)
def test_env_base_lists_generated_envs(tox_project: ToxProjectCreator, tox_toml: str, expected: list[str]) -> None:
    result = tox_project({"tox.toml": textwrap.dedent(tox_toml)}).run("l")
    result.assert_success()
    assert [env for env in expected if env in result.out] == expected


def test_env_base_config_inheritance(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.lib]
            factors = ["a", "b"]
            package = "skip"
            description = "from env_base"
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    outcome = project.run("c", "-e", "lib-a", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:lib-a]\ndescription = from env_base\n", "")


def test_env_base_inherits_from_env_run_base(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_run_base]
            description = "from run_base"

            [env_base.lib]
            factors = ["a"]
            package = "skip"
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    outcome = project.run("c", "-e", "lib-a", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:lib-a]\ndescription = from run_base\n", "")


def test_env_base_factor_conditionals(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.django]
            factors = [["a", "b"], ["py314", "py315"]]
            package = "skip"
            description = {replace = "if", condition = "factor.py315", then = "uses315", else = "uses314"}
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    outcome = project.run("c", "-e", "django-a-py314", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:django-a-py314]\ndescription = uses314\n", "")
    outcome = project.run("c", "-e", "django-b-py315", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:django-b-py315]\ndescription = uses315\n", "")


def test_env_base_template_not_listed(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.lib]
            factors = ["a", "b"]
            package = "skip"
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    result = project.run("l")
    result.assert_success()
    lines = result.out.splitlines()
    env_names = [line.split()[0] for line in lines if line.strip() and " -> " in line]
    assert "lib" not in env_names


def test_env_base_explicit_env_override(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.lib]
            factors = ["a", "b"]
            package = "skip"
            description = "from base"
            commands = [["python", "-c", "print('ok')"]]

            [env.lib-a]
            description = "overridden"
        """),
    })
    outcome = project.run("c", "-e", "lib-a", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:lib-a]\ndescription = overridden\n", "")
    outcome = project.run("c", "-e", "lib-b", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:lib-b]\ndescription = from base\n", "")


def test_env_base_no_unused_warnings(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.lib]
            factors = ["a"]
            package = "skip"
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    outcome = project.run("c", "-e", "lib-a")
    outcome.assert_success()
    assert "# !!! unused: " not in outcome.out


def test_env_base_generated_envs_can_run(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.task]
            factors = ["a"]
            package = "skip"
            commands = [["python", "-c", "print('hello')"]]
        """),
    })
    result = project.run("r", "-e", "task-a")
    result.assert_success()
    assert "hello" in result.out


def test_env_base_pyproject_toml(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": textwrap.dedent("""\
            [tool.tox.env_base.lib]
            factors = ["a", "b"]
            package = "skip"
            description = "pyproject"
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    outcome = project.run("c", "-e", "lib-a", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:lib-a]\ndescription = pyproject\n", "")


def test_env_base_missing_factors(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.lib]
            package = "skip"
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    result = project.run("l")
    result.assert_failed()
    assert "env_base.lib requires a 'factors' key; use [env.lib] for single environments" in result.out


def test_env_base_factors_not_a_list(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.lib]
            factors = "bad"
            package = "skip"
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    result = project.run("l")
    result.assert_failed()
    assert "env_base.lib.factors must be a list" in result.out


@pytest.mark.parametrize(
    ("first", "second", "first_factors", "second_factors"),
    [
        ("test", "test-unit", '[["unit"], ["py313"]]', '["py313"]'),
        ("test-unit", "test", '["py313"]', '[["unit"], ["py313"]]'),
    ],
)
def test_env_base_rejects_generated_name_conflict(
    tox_project: ToxProjectCreator,
    first: str,
    second: str,
    first_factors: str,
    second_factors: str,
) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent(f"""\
            [env_base.{first}]
            factors = {first_factors}
            package = "skip"
            commands = [["python", "-c", "print('suite A')"]]

            [env_base.{second}]
            factors = {second_factors}
            package = "skip"
            commands = [["python", "-c", "print('suite B')"]]
        """),
    })
    result = project.run("l")
    result.assert_failed()
    assert f"env_base.{first} and env_base.{second} both generate environment test-unit-py313" in result.out


def test_env_base_env_run_base_override_order(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_run_base]
            description = "from run_base"

            [env_base.lib]
            factors = ["a"]
            package = "skip"
            description = "from env_base"
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    outcome = project.run("c", "-e", "lib-a", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:lib-a]\ndescription = from env_base\n", "")


def test_env_base_core_no_unused_warning(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.lib]
            factors = ["a"]
            package = "skip"
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    outcome = project.run("c", "--core")
    outcome.assert_success()
    assert "# !!! unused: " not in outcome.out


def test_env_base_deps_from_template(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.lib]
            factors = ["a"]
            package = "skip"
            deps = ["pytest>=8", "coverage"]
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    outcome = project.run("c", "-e", "lib-a", "-k", "deps")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:lib-a]\ndeps =\n  pytest>=8\n  coverage\n", "")


def test_env_base_doc_howto_override(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.django]
            factors = [
                {"prefix" = "py3", "start" = 13, "stop" = 14},
                ["django42", "django50"],
            ]
            package = "skip"
            deps = ["pytest"]
            commands = [["python", "-c", "print('ok')"]]

            [env.django-py314-django50]
            description = "bleeding edge"
        """),
    })
    outcome = project.run("c", "-e", "django-py314-django50", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:django-py314-django50]\ndescription = bleeding edge\n", "")


def test_env_base_keyed_factor_description(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.sync]
            factors = [{ecosystem = ["oci", "python"]}]
            package = "skip"
            description = "Sync {factor:ecosystem} artifacts"
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    outcome = project.run("c", "-e", "sync-oci", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:sync-oci]\ndescription = Sync oci artifacts\n", "")
    outcome = project.run("c", "-e", "sync-python", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:sync-python]\ndescription = Sync python artifacts\n", "")


@pytest.mark.parametrize(
    ("env_name", "expected"),
    [
        pytest.param("build-flit-core", "flit-core", id="hyphenated"),
        pytest.param("build-flit", "flit", id="prefix-of-hyphenated"),
    ],
)
def test_env_base_keyed_factor_hyphenated_value(tox_project: ToxProjectCreator, env_name: str, expected: str) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.build]
            factors = [{backend = ["flit", "flit-core"]}]
            package = "skip"
            description = "Build with {factor:backend}"
        """),
    })
    outcome = project.run("c", "-e", env_name, "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(f"[testenv:{env_name}]\ndescription = Build with {expected}\n", "")


def test_env_base_keyed_factor_two_groups(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.sync]
            factors = [{ecosystem = ["oci", "python"]}, {target = ["pw", "tt"]}]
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


def test_env_base_positional_factor_description(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.sync]
            factors = [["oci", "python"], ["pw", "tt"]]
            package = "skip"
            description = "Sync {factor:0} to {factor:1}"
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    outcome = project.run("c", "-e", "sync-oci-pw", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:sync-oci-pw]\ndescription = Sync oci to pw\n", "")


@pytest.mark.parametrize(
    ("env_name", "expected"),
    [
        pytest.param("sync-oci-pw", "Sync oci to pw", id="first-base"),
        pytest.param("build-api-debug", "Build api debug", id="second-base"),
    ],
)
def test_env_base_positional_factor_per_base(tox_project: ToxProjectCreator, env_name: str, expected: str) -> None:
    outcome: Final[ToxRunOutcome] = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.sync]
            factors = [["oci", "python"], ["pw", "tt"]]
            description = "Sync {factor:0} to {factor:1}"

            [env_base.build]
            factors = [["api", "web"], ["debug", "release"]]
            description = "Build {factor:0} {factor:1}"
        """),
    }).run("c", "-e", env_name, "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(f"[testenv:{env_name}]\ndescription = {expected}\n", "")


def test_env_base_factor_labels_with_env_list_product(tox_project: ToxProjectCreator) -> None:
    outcome: Final[ToxRunOutcome] = tox_project({
        "tox.toml": textwrap.dedent("""\
            env_list = [{ product = [["web"], { stack = ["flask", "django"] }] }]

            [env_base.task]
            factors = [["oci", "python"], ["flask", "django"]]
            description = "Run {factor:0} on {factor:stack}"
        """),
    }).run("c", "-e", "task-oci-flask", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:task-oci-flask]\ndescription = Run oci on flask\n", "")


@pytest.mark.parametrize(
    ("env_name", "expected"),
    [
        pytest.param("migrate-py312-py313", "py312 to py313", id="ascending"),
        pytest.param("migrate-py313-py312", "py313 to py312", id="descending"),
        pytest.param("migrate-py313-py313", "py313 to py313", id="same"),
    ],
)
def test_env_base_factor_labels_sharing_a_value(tox_project: ToxProjectCreator, env_name: str, expected: str) -> None:
    outcome: Final[ToxRunOutcome] = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.migrate]
            factors = [{ source = ["py312", "py313"] }, { target = ["py312", "py313"] }]
            description = "{factor:source} to {factor:target}"
        """),
    }).run("c", "-e", env_name, "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(f"[testenv:{env_name}]\ndescription = {expected}\n", "")


def test_env_base_factor_labels_do_not_cross_bases(tox_project: ToxProjectCreator) -> None:
    outcome: Final[ToxRunOutcome] = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.first]
            factors = [{target = ["x", "y"]}]

            [env_base.second]
            factors = [["x", "z"]]
            description = "Selected [{factor:target:missing}]"
        """),
    }).run("c", "-e", "second-x", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:second-x]\ndescription = Selected [missing]\n", "")


def test_env_base_keyed_factor_mixed_with_plain(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.task]
            factors = [["a", "b"], {target = ["x", "y"]}]
            package = "skip"
            description = "{factor:0} on {factor:target}"
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    outcome = project.run("c", "-e", "task-a-x", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:task-a-x]\ndescription = a on x\n", "")


def test_env_base_keyed_factor_in_commands(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.sync]
            factors = [{ecosystem = ["oci", "python"]}]
            package = "skip"
            commands = [["python", "-c", "print('{factor:ecosystem}')"]]
        """),
    })
    result = project.run("r", "-e", "sync-oci")
    result.assert_success()
    assert "oci" in result.out


def test_env_base_factor_label_no_match_returns_empty(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.task]
            factors = [{ecosystem = ["oci", "python"]}]
            package = "skip"
            description = "Got [{factor:ecosystem}]"
            commands = [["python", "-c", "print('ok')"]]

            [env.other]
            description = "No match [{factor:ecosystem}]"
        """),
    })
    outcome = project.run("c", "-e", "other", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:other]\ndescription = No match []\n", "")


def test_env_base_factor_label_with_default(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.task]
            factors = [{ecosystem = ["oci", "python"]}]
            package = "skip"
            description = "Type is {factor:unknown:fallback}"
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    outcome = project.run("c", "-e", "task-oci", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:task-oci]\ndescription = Type is fallback\n", "")


def test_env_base_labeled_range_factor_group(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.task]
            factors = [
                {py_version = {prefix = "3.", start = 12, stop = 13}},
                {django_version = ["django42", "django50"]},
            ]
            package = "skip"
            description = "{factor:py_version} with {factor:django_version}"
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    outcome = project.run("c", "-e", "task-3.12-django42", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:task-3.12-django42]\ndescription = 3.12 with django42\n", "")
    outcome = project.run("c", "-e", "task-3.13-django50", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:task-3.13-django50]\ndescription = 3.13 with django50\n", "")


def test_env_list_product_labeled_range_factor_group(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            env_list = [
                { product = [["sync"], {py_version = {prefix = "3.", start = 12, stop = 13}}] },
            ]

            [env_run_base]
            package = "skip"
            description = "Sync on {factor:py_version}"
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    outcome = project.run("c", "-e", "sync-3.13", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:sync-3.13]\ndescription = Sync on 3.13\n", "")


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        pytest.param("task-django42", "django42", id="active-factor-wins"),
        pytest.param("other", "django50", id="group-default"),
        pytest.param("inline", "django42", id="inline-default-wins"),
        pytest.param("empty-inline", "", id="empty-inline-default-wins"),
    ],
)
def test_env_base_factor_group_default(tox_project: ToxProjectCreator, env: str, expected: str) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.task]
            factors = [{django_version = {values = ["django42", "django50"], default = "django50"}}]
            package = "skip"
            description = "Test {factor:django_version}"
            commands = [["python", "-c", "print('ok')"]]

            [env.other]
            description = "Test {factor:django_version}"

            [env.inline]
            description = "Test {factor:django_version:django42}"

            [env.empty-inline]
            description = "Test {factor:django_version:}"
        """),
    })
    outcome = project.run("c", "-e", env, "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(f"[testenv:{env}]\ndescription = Test {expected}\n", "")


def test_env_base_factor_default_posargs_not_substituted(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOST", "7")
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.task]
            factors = [{django_version = ["django42", "django50"]}]
            package = "skip"
            description = "Test {factor:unknown:{posargs}-{env:HOST}}"
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    outcome = project.run("c", "-e", "task-django42", "-k", "description", "--", "{env_name} x")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:task-django42]\ndescription = Test '{env_name} x'-7\n", "")


@pytest.mark.parametrize(
    ("override", "arg", "expected"),
    [
        pytest.param("django60", "{env_name} x", "django60/'{env_name} x'", id="posargs"),
        pytest.param("[]", "x", "[]/x", id="override-brackets"),
    ],
)
def test_env_base_factor_env_override_next_to_posargs(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, override: str, arg: str, expected: str
) -> None:
    monkeypatch.setenv("TOX_FACTOR_django_version", override)
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.task]
            factors = [{django_version = ["django42", "django50"]}]
            package = "skip"
            set_env.A = "{factor:django_version}/{posargs}"
            description = "{env:A}"
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    outcome = project.run("c", "-e", "task-django42", "-k", "description", "--", arg)
    outcome.assert_success()
    outcome.assert_out_err(f"[testenv:task-django42]\ndescription = {expected}\n", "")


@pytest.mark.parametrize(
    ("variable", "reference", "override", "expected"),
    [
        pytest.param(
            "TOX_FACTOR_django_version", "{factor:django_version}", "django60", "django60", id="declared-label"
        ),
        pytest.param("TOX_FACTOR_unknown", "{factor:unknown:fallback}", "django60", "fallback", id="unknown-label"),
        pytest.param("TOX_FACTOR_django_version", "{factor:django_version}", "", "", id="empty-override"),
        pytest.param(
            "TOX_FACTOR_django_version",
            "{factor:django_version:fallback}",
            "",
            "",
            id="empty-override-beats-inline-default",
        ),
        pytest.param(
            "TOX_FACTOR_django_version", "{factor:django_version}", "{env_name}", "{env_name}", id="not-substituted"
        ),
    ],
)
def test_env_base_factor_env_override(
    tox_project: ToxProjectCreator,
    monkeypatch: pytest.MonkeyPatch,
    variable: str,
    reference: str,
    override: str,
    expected: str,
) -> None:
    monkeypatch.setenv(variable, override)
    project = tox_project({
        "tox.toml": textwrap.dedent(f"""\
            [env_base.task]
            factors = [{{django_version = ["django42", "django50"]}}]
            package = "skip"
            description = "Test [{reference}]"
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    outcome = project.run("c", "-e", "task-django42", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(f"[testenv:task-django42]\ndescription = Test [{expected}]\n", "")


def test_env_base_factor_group_default_reaches_deps(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": textwrap.dedent("""\
            [env_base.task]
            factors = [{django_version = {values = ["42", "50"], default = "50"}}]
            package = "skip"
            deps = ["Django=={factor:django_version}"]
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    outcome = project.run("c", "-e", "task-42", "-k", "deps")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:task-42]\ndeps = Django==42\n", "")
