from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, List, Literal, Optional, Set  # ruff:ignore[deprecated-import]  # tests deprecated alias

import pytest

from tox.config.loader.api import ConfigLoadArgs, Override
from tox.config.loader.memory import MemoryLoader
from tox.config.loader.replacer import HostText, LoadedText, RawText
from tox.config.types import Command, EnvList
from tox.report import HandledError


def test_memory_loader_repr() -> None:
    loader = MemoryLoader(a=1)
    assert repr(loader) == "MemoryLoader"


def test_memory_loader_override() -> None:
    loader = MemoryLoader(a=1)
    loader.overrides["a"] = [Override("a=2")]
    loaded = loader.load("a", of_type=int, conf=None, factory=None, args=ConfigLoadArgs([], "name", None))
    assert loaded == 2


@pytest.mark.parametrize(
    ("value", "of_type", "outcome"),
    [
        pytest.param(True, bool, True, id="bool_true"),
        pytest.param(1, int, 1, id="int_1"),
        pytest.param("magic", str, "magic", id="str_magic"),
        pytest.param(HostText("fast"), Literal["fast"], "fast", id="literal-host"),
        pytest.param(LoadedText("fast"), Literal["fast"], "fast", id="literal-loaded"),
        pytest.param(RawText("fast"), Literal["fast"], "fast", id="literal-raw"),
        pytest.param({"1"}, set[str], {"1"}, id="set_str_1"),
        # tests the typing alias form
        pytest.param({"1"}, Set[str], {"1"}, id="set_typing_str_1"),  # ruff:ignore[non-pep585-annotation]
        pytest.param([1], list[int], [1], id="list_int_1"),
        # tests the typing alias form
        pytest.param([1], List[int], [1], id="list_typing_int_1"),  # ruff:ignore[non-pep585-annotation]
        pytest.param({1: 2}, dict[int, int], {1: 2}, id="dict_int_int_1_2"),
        # tests the typing alias form
        pytest.param({1: 2}, Dict[int, int], {1: 2}, id="dict_int_int_1_2"),  # ruff:ignore[non-pep585-annotation]
        pytest.param(Path.cwd(), Path, Path.cwd(), id="path_cwd"),
        pytest.param(Command(["a"]), Command, Command(["a"]), id="command_a"),
        pytest.param(EnvList("a,b"), EnvList, EnvList("a,b"), id="envlist_a_b"),
        # tests the typing alias form
        pytest.param(1, Optional[int], 1, id="optional_int_1"),  # ruff:ignore[non-pep604-annotation-optional]
        # tests the typing alias form
        pytest.param("1", Optional[str], "1", id="optional_str_1"),  # ruff:ignore[non-pep604-annotation-optional]
        pytest.param(1, int | None, 1, id="int_or_none_1"),
        pytest.param("1", str | None, "1", id="str_or_none_1"),
        pytest.param(0, bool, False, id="bool_false_from_0"),
        pytest.param(1, bool, True, id="bool_true_from_1"),
        pytest.param("1", int, 1, id="int_from_str_1"),
        pytest.param(1, str, "1", id="str_from_int_1"),
        pytest.param({1}, set[str], {"1"}, id="set_str_from_int_1"),
        pytest.param({"1"}, list[int], [1], id="list_int_from_str_1"),
        pytest.param({"1": "2"}, dict[int, int], {1: 2}, id="dict_int_int_from_str_1_2"),
        # the raw os.getcwd string is the input
        pytest.param(os.getcwd(), Path, Path.cwd(), id="path_from_getcwd"),  # ruff:ignore[os-getcwd]
        pytest.param("pip list", Command, Command(["pip", "list"]), id="command_pip_list"),
        pytest.param("a\nb", EnvList, EnvList(["a", "b"]), id="envlist_a_b_newline"),
        # tests the typing alias form
        pytest.param("1", Optional[int], 1, id="optional_int_from_str_1"),  # ruff:ignore[non-pep604-annotation-optional]
        pytest.param("1", int | None, 1, id="int_or_none_from_str_1"),
    ],
)
def test_memory_loader(
    value: object,  # simplint: ignore[imprecise-annotation]  # test values have any type
    of_type: type,
    outcome: object,  # simplint: ignore[imprecise-annotation]  # test values have any type
) -> None:
    loader = MemoryLoader(a=value, kwargs={})
    loaded = loader.load("a", of_type=of_type, conf=None, factory=None, args=ConfigLoadArgs([], "name", None))
    assert loaded == outcome


@pytest.mark.parametrize(
    ("value", "of_type", "msg"),
    [
        pytest.param("m", int, "invalid literal for int", id="int"),
        pytest.param({"m"}, set[int], "invalid literal for int", id="set"),
        pytest.param(["m"], list[int], "invalid literal for int", id="list"),
        pytest.param({"m": 1}, dict[int, int], "invalid literal for int", id="dict-key"),
        pytest.param({1: "m"}, dict[int, int], "invalid literal for int", id="dict-value"),
        pytest.param(object, Path, r"str(, bytes)? or (an )?os\.PathLike object", id="path"),
        pytest.param(1, Command, "1", id="command"),
        pytest.param(1, EnvList, "1", id="env-list"),
        pytest.param(True, Literal[1], r"True must be one of \(1,\)", id="literal-bool-for-int"),
        pytest.param(1, Literal[True], r"1 must be one of \(True,\)", id="literal-int-for-bool"),
    ],
)
def test_memory_loader_fails_invalid(
    value: object,  # simplint: ignore[imprecise-annotation]  # test values have any type
    of_type: type,
    msg: str,
) -> None:
    loader = MemoryLoader(a=value, kwargs={})
    args = ConfigLoadArgs([], "name", None)
    with pytest.raises(HandledError, match=rf"failed to load core\.a: .*{msg}"):
        loader.load("a", of_type=of_type, conf=None, factory=None, args=args)


def test_memory_found_keys() -> None:
    loader = MemoryLoader(a=1, c=2)
    assert loader.found_keys() == {"a", "c"}


def test_memory_loader_contains() -> None:
    loader = MemoryLoader(a=1)
    assert "a" in loader
    assert "b" not in loader
