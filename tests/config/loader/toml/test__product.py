from __future__ import annotations

import re
import textwrap
from typing import TYPE_CHECKING

import pytest

from tox.config.loader.ini.factor import LATEST_PYTHON_MINOR_MAX, LATEST_PYTHON_MINOR_MIN
from tox.config.loader.toml import (
    expand_factor_group,
    expand_product,
    extract_default,
    extract_label,
)

if TYPE_CHECKING:
    from tox.config.loader.toml import TomlTypes
    from tox.pytest import ToxProjectCreator


def test_expand_product_two_groups() -> None:
    result = expand_product({"product": [["a", "b"], ["x", "y"]]})
    assert result == ["a-x", "a-y", "b-x", "b-y"]


def test_expand_product_three_groups() -> None:
    result = expand_product({"product": [["a"], ["b", "c"], ["d"]]})
    assert result == ["a-b-d", "a-c-d"]


def test_expand_product_single_group() -> None:
    result = expand_product({"product": [["a", "b"]]})
    assert result == ["a", "b"]


def test_expand_product_empty() -> None:
    assert expand_product({"product": []}) == []


def test_expand_product_with_exclusion() -> None:
    result = expand_product({"product": [["a", "b"], ["x", "y"]], "exclude": ["a-y", "b-x"]})
    assert result == ["a-x", "b-y"]


def test_expand_product_exclusion_miss_is_ignored() -> None:
    result = expand_product({"product": [["a"], ["x"]], "exclude": ["nonexistent"]})
    assert result == ["a-x"]


def test_expand_product_not_list() -> None:
    with pytest.raises(TypeError, match="product value must be a list"):
        expand_product({"product": "bad"})


@pytest.mark.parametrize(
    ("exclude", "message"),
    [
        pytest.param("a", "product exclude must be a list, got str", id="str"),
        pytest.param("", "product exclude must be a list, got str", id="empty-str"),
        pytest.param(False, "product exclude must be a list, got bool", id="false"),
        pytest.param(0, "product exclude must be a list, got int", id="zero"),
        pytest.param({}, "product exclude must be a list, got dict", id="empty-dict"),
        pytest.param([1], "product exclude items must be strings, got int", id="int-item"),
        pytest.param([{"a": "b"}], "product exclude items must be strings, got dict", id="dict-item"),
    ],
)
@pytest.mark.parametrize("groups", [pytest.param([["a"]], id="groups"), pytest.param([], id="no-groups")])
def test_expand_product_exclude_invalid(exclude: TomlTypes, message: str, groups: TomlTypes) -> None:
    with pytest.raises(TypeError, match=message):
        expand_product({"product": groups, "exclude": exclude})


def test_expand_factor_group_list() -> None:
    assert expand_factor_group(["py312", "py313"]) == ["py312", "py313"]


def test_expand_factor_group_range_dict() -> None:
    assert expand_factor_group({"prefix": "py3", "start": 12, "stop": 14}) == ["py312", "py313", "py314"]


@pytest.mark.parametrize(
    ("group", "expected"),
    [
        pytest.param(
            {"prefix": "py", "start": 310}, [f"py3{v}" for v in range(10, LATEST_PYTHON_MINOR_MAX + 1)], id="start"
        ),
        pytest.param(
            {"prefix": "py", "stop": 300 + LATEST_PYTHON_MINOR_MIN + 1},
            [f"py3{LATEST_PYTHON_MINOR_MIN}", f"py3{LATEST_PYTHON_MINOR_MIN + 1}"],
            id="stop",
        ),
        pytest.param({"prefix": "db", "start": 405}, ["db405"], id="non-python-start"),
    ],
)
def test_expand_factor_group_open_range_dict(group: TomlTypes, expected: list[str]) -> None:
    assert expand_factor_group(group) == expected


def test_expand_factor_group_bad_type() -> None:
    with pytest.raises(TypeError, match="factor group must be a list, a range dict, or a labeled dict"):
        expand_factor_group(42)


def test_expand_factor_group_dict_no_prefix() -> None:
    with pytest.raises(TypeError, match="factor group must be a list, a range dict, or a labeled dict"):
        expand_factor_group({"start": 1, "stop": 3})


def test_expand_factor_group_list_with_dict_item_hints_unnesting() -> None:
    with pytest.raises(TypeError, match=r"factor group list items must be strings, got dict.*sibling factor groups"):
        expand_factor_group([{"prefix": "py3", "start": 9, "stop": 14}])


def test_expand_factor_group_list_with_int_item_plain_error() -> None:
    with pytest.raises(TypeError, match=r"factor group list items must be strings, got int$"):
        expand_factor_group(["py312", 42])


def test_expand_factor_group_keyed_dict() -> None:
    assert expand_factor_group({"ecosystem": ["oci", "python"]}) == ["oci", "python"]


def test_expand_factor_group_keyed_dict_bad_value_type() -> None:
    with pytest.raises(TypeError, match="labeled factor group 'ecosystem' must map to a list, a range dict, or a"):
        expand_factor_group({"ecosystem": "oci"})


def test_expand_factor_group_keyed_range_dict() -> None:
    assert expand_factor_group({"py_version": {"prefix": "3.", "start": 12, "stop": 14}}) == ["3.12", "3.13", "3.14"]


def test_extract_label_keyed_range_dict() -> None:
    assert extract_label({"py_version": {"prefix": "3.", "start": 12}}) == "py_version"


def test_expand_factor_group_reserved_label() -> None:
    with pytest.raises(TypeError, match="'env' is reserved and cannot be used as a factor label"):
        expand_factor_group({"env": ["a", "b"]})


def test_expand_factor_group_reserved_label_factor() -> None:
    with pytest.raises(TypeError, match="'factor' is reserved and cannot be used as a factor label"):
        expand_factor_group({"factor": ["a", "b"]})


def test_expand_factor_group_keyed_values_dict() -> None:
    assert expand_factor_group({"django_version": {"values": ["django42", "django50"]}}) == ["django42", "django50"]


def test_expand_factor_group_keyed_values_not_a_list() -> None:
    with pytest.raises(TypeError, match="labeled factor group 'django_version' 'values' must be a list, got str"):
        expand_factor_group({"django_version": {"values": "django42"}})


def test_expand_factor_group_keyed_dict_without_prefix_or_values() -> None:
    with pytest.raises(TypeError, match="labeled factor group 'py_version' maps to a dict with neither a 'prefix'"):
        expand_factor_group({"py_version": {"start": 12, "stop": 14}})


@pytest.mark.parametrize(
    ("group", "message"),
    [
        pytest.param(
            {"django": ["dj42", 42]}, "labeled factor group 'django' list items must be strings, got int", id="list-int"
        ),
        pytest.param(
            {"django": ["dj42", True]},
            "labeled factor group 'django' list items must be strings, got bool",
            id="list-bool",
        ),
        pytest.param(
            {"django": ["dj42", {"prefix": "dj", "start": 1, "stop": 2}]},
            "labeled factor group 'django' list items must be strings, got dict",
            id="list-dict",
        ),
        pytest.param(
            {"django": {"values": ["dj42", 42]}},
            "labeled factor group 'django' 'values' items must be strings, got int",
            id="values-int",
        ),
        pytest.param(
            {"django": {"values": ["dj42", False]}},
            "labeled factor group 'django' 'values' items must be strings, got bool",
            id="values-bool",
        ),
        pytest.param(
            {"django": {"values": ["dj42", {"a": "b"}]}},
            "labeled factor group 'django' 'values' items must be strings, got dict",
            id="values-dict",
        ),
        pytest.param(
            {"prefix": 3, "start": 12, "stop": 13}, "range 'prefix' must be a string, got int", id="prefix-int"
        ),
        pytest.param(
            {"prefix": True, "start": 12, "stop": 13}, "range 'prefix' must be a string, got bool", id="prefix-bool"
        ),
        pytest.param(
            {"prefix": ["py"], "start": 12, "stop": 13}, "range 'prefix' must be a string, got list", id="prefix-list"
        ),
    ],
)
def test_expand_factor_group_rejects_non_string_value(group: TomlTypes, message: str) -> None:
    with pytest.raises(TypeError, match=re.escape(message)):
        expand_factor_group(group)


@pytest.mark.parametrize(
    ("tox_toml", "expected"),
    [
        pytest.param(
            'env_list = [{ django = [42] }]\n[env_run_base]\npackage = "skip"\n',
            "labeled factor group 'django' list items must be strings, got int",
            id="labeled-list",
        ),
        pytest.param(
            'env_list = [{ django = { values = [true] } }]\n[env_run_base]\npackage = "skip"\n',
            "labeled factor group 'django' 'values' items must be strings, got bool",
            id="labeled-values",
        ),
        pytest.param(
            'env_list = [{ prefix = 3, start = 12, stop = 13 }]\n[env_run_base]\npackage = "skip"\n',
            "failed to load core.env_list: range 'prefix' must be a string, got int",
            id="range-prefix",
        ),
        pytest.param(
            '[env_base.task]\nfactors = [{ django = [42] }]\npackage = "skip"\n',
            "labeled factor group 'django' list items must be strings, got int",
            id="env-base-labeled",
        ),
        pytest.param(
            '[env_base.task]\nfactors = ["lint", true]\npackage = "skip"\n',
            "factor group list items must be strings, got bool",
            id="env-base-flat-bool",
        ),
        pytest.param(
            '[env_base.task]\nfactors = [42]\npackage = "skip"\n',
            "factor group list items must be strings, got int",
            id="env-base-flat-int",
        ),
    ],
)
def test_toml_invalid_factor_group_reports_handled_error(
    tox_project: ToxProjectCreator, tox_toml: str, expected: str
) -> None:
    outcome = tox_project({"tox.toml": tox_toml}).run("l")
    outcome.assert_failed(code=-2)
    outcome.assert_out_err(f"ROOT: HandledError| {expected}\n", "")


@pytest.mark.parametrize(
    ("group", "values", "expected"),
    [
        pytest.param(
            {"django_version": {"values": ["django42", "django50"], "default": "django50"}},
            ["django42", "django50"],
            "django50",
            id="values-dict",
        ),
        pytest.param(
            {"prefix": "py3", "start": 12, "stop": 13, "default": "py313"},
            ["py312", "py313"],
            "py313",
            id="range-dict",
        ),
        pytest.param({"ecosystem": ["oci", "python"]}, ["oci", "python"], None, id="labeled-list"),
        pytest.param(["oci", "python"], ["oci", "python"], None, id="plain-list"),
    ],
)
def test_extract_default(group: TomlTypes, values: list[str], expected: str | None) -> None:
    assert extract_default(group, values) == expected


@pytest.mark.parametrize(
    ("group", "values", "message"),
    [
        pytest.param(
            {"py_version": {"values": ["a"], "default": 3}},
            ["a"],
            "factor group 'default' must be a string, got int",
            id="not-a-string",
        ),
        pytest.param(
            {"py_version": {"values": ["a", "b"], "default": "nope"}},
            ["a", "b"],
            "factor group 'default' 'nope' is not one of its factors: a, b",
            id="not-a-factor",
        ),
    ],
)
def test_extract_default_invalid(group: TomlTypes, values: list[str], message: str) -> None:
    with pytest.raises(TypeError, match=message):
        extract_default(group, values)


def test_extract_label_keyed_dict() -> None:
    assert extract_label({"ecosystem": ["oci", "python"]}) == "ecosystem"


def test_extract_label_plain_list() -> None:
    assert extract_label(["oci", "python"]) is None


def test_extract_label_range_dict() -> None:
    assert extract_label({"prefix": "py3", "start": 12, "stop": 14}) is None


def test_extract_label_multi_key_dict() -> None:
    assert extract_label({"a": [1], "b": [2]}) is None


@pytest.mark.parametrize(
    ("start", "stop", "expected"),
    [
        pytest.param(12, 14, ["py312", "py313", "py314"], id="ascending"),
        pytest.param(14, 12, ["py314", "py313", "py312"], id="descending"),
        pytest.param(13, 13, ["py313"], id="single"),
    ],
)
def test_expand_range_closed(start: int, stop: int, expected: list[str]) -> None:
    assert expand_factor_group({"prefix": "py3", "start": start, "stop": stop}) == expected


def test_expand_range_open_stop() -> None:
    result = expand_factor_group({"prefix": "py3", "start": 12})
    assert result == [f"py3{i}" for i in range(12, LATEST_PYTHON_MINOR_MAX + 1)]


def test_expand_range_open_start() -> None:
    result = expand_factor_group({"prefix": "py3", "stop": 13})
    assert result == [f"py3{i}" for i in range(LATEST_PYTHON_MINOR_MIN, 14)]


@pytest.mark.parametrize(
    ("key", "bound"),
    [
        pytest.param("start", LATEST_PYTHON_MINOR_MAX + 1, id="start-past-max"),
        pytest.param("stop", LATEST_PYTHON_MINOR_MIN - 1, id="stop-below-min"),
    ],
)
def test_expand_range_open_bound_outside_window(key: str, bound: int) -> None:
    assert expand_factor_group({"prefix": "py3", key: bound}) == [f"py3{bound}"]


def test_expand_range_no_bounds() -> None:
    with pytest.raises(TypeError, match="range must have at least 'start' or 'stop'"):
        expand_factor_group({"prefix": "py3"})


@pytest.mark.parametrize("key", ["start", "stop"])
@pytest.mark.parametrize(
    "value",
    [
        pytest.param("13", id="str"),
        pytest.param(13.0, id="float"),
        pytest.param(True, id="true"),
        pytest.param(False, id="false"),
    ],
)
def test_expand_range_bound_not_int(key: str, value: TomlTypes) -> None:
    with pytest.raises(TypeError, match=f"range '{key}' must be an integer, got {type(value).__name__}"):
        expand_factor_group({"prefix": "py3", "start": 12, "stop": 14, key: value})


def test_expand_product_mixed_list_and_range() -> None:
    result = expand_product({
        "product": [
            {"prefix": "py3", "start": 12, "stop": 13},
            ["django42", "django50"],
        ],
    })
    assert result == ["py312-django42", "py312-django50", "py313-django42", "py313-django50"]


@pytest.mark.parametrize(
    ("env_list", "present", "absent"),
    [
        pytest.param(
            '{ product = [["py312", "py313"], ["django42", "django50"]] }',
            ["py312-django42", "py312-django50", "py313-django42", "py313-django50"],
            [],
            id="product",
        ),
        pytest.param(
            '"lint", { product = [["py312", "py313"], ["django42"]] }, "docs"',
            ["lint", "py312-django42", "py313-django42", "docs"],
            [],
            id="product-mixed-with-literals",
        ),
        pytest.param(
            '{ product = [{ prefix = "py3", start = 12, stop = 13 }, ["django42"]] }',
            ["py312-django42", "py313-django42"],
            [],
            id="product-with-range",
        ),
        pytest.param(
            '{ product = [["py312", "py313"], ["django42", "django50"]], exclude = ["py312-django50"] }',
            ["py312-django42", "py313-django42", "py313-django50"],
            ["py312-django50"],
            id="product-with-exclusion",
        ),
        pytest.param(
            '{ product = [["py312"], ["django42"]] }, { product = [["py313"], ["flask20"]] }',
            ["py312-django42", "py313-flask20"],
            [],
            id="multiple-products",
        ),
        pytest.param(
            '{ product = [["sync"], {ecosystem = ["oci", "python"]}, {target = ["pw", "tt"]}] }',
            ["sync-oci-pw", "sync-oci-tt", "sync-python-pw", "sync-python-tt"],
            [],
            id="product-keyed-groups",
        ),
        pytest.param(
            '"lint", { prefix = "py3", start = 12, stop = 14 }',
            ["lint", "py312", "py313", "py314"],
            [],
            id="bare-range-dict",
        ),
        pytest.param('{ ecosystem = ["oci", "python"] }', ["oci", "python"], [], id="bare-labeled-dict"),
        pytest.param(
            (
                '{ prefix = "py3", start = 12, stop = 13 }, '
                '{ product = [["min"], { prefix = "py3", start = 12, stop = 13 }] }'
            ),
            ["py312", "py313", "min-py312", "min-py313"],
            [],
            id="bare-range-mixed-with-product",
        ),
    ],
)
def test_env_list_lists_expected_envs(
    tox_project: ToxProjectCreator, env_list: str, present: list[str], absent: list[str]
) -> None:
    tox_toml = f"""\
        env_list = [{env_list}]

        [env_run_base]
        package = "skip"
        commands = [["python", "-c", "print('ok')"]]
    """
    result = tox_project({"tox.toml": textwrap.dedent(tox_toml)}).run("l")
    result.assert_success()
    assert [env for env in present if env in result.out] == present
    assert [env for env in absent if env in result.out] == []


def test_product_deduplication(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({
        "tox.toml": textwrap.dedent("""\
            env_list = [
                "py312-django42",
                { product = [["py312"], ["django42"]] },
            ]

            [env_run_base]
            package = "skip"
            commands = [["python", "-c", "print('ok')"]]
        """),
    })
    result = proj.run("l")
    result.assert_success()
    assert result.out.count("py312-django42") == 1
