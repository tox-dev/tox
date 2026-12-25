from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest

from tox.config.loader.toml._validate import validate  # ruff: ignore[import-private-name]


def test_validate_set_and_frozenset() -> None:
    assert validate({"a", "b"}, set[str]) == {"a", "b"}  # type: ignore[arg-type]
    assert validate(frozenset({"a"}), frozenset[str]) == frozenset({"a"})  # type: ignore[arg-type]

    with pytest.raises(TypeError, match="is not set"):
        validate(["a"], set[str])
    with pytest.raises(TypeError, match="is not of type 'str'"):
        validate({1}, set[str])  # type: ignore[arg-type]


def test_validate_tuple() -> None:
    assert validate(("a", "b"), tuple[str, ...]) == ("a", "b")  # type: ignore[arg-type]
    assert validate((1, "a"), tuple[int, str]) == (1, "a")  # type: ignore[arg-type]

    with pytest.raises(TypeError, match="is not tuple"):
        validate(["a"], tuple[str, ...])
    with pytest.raises(TypeError, match="does not have length 2"):
        validate((1,), tuple[int, str])  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="is not of type 'str'"):
        validate((1, 2), tuple[int, str])  # type: ignore[arg-type]


def test_validate_other_parameterized_generic() -> None:
    result: Any = validate(["a"], Sequence[str])  # type: ignore[type-abstract]
    assert result == ["a"]

    with pytest.raises(TypeError, match="is not of type 'Sequence'"):
        validate(123, Sequence[str])  # type: ignore[type-abstract]
