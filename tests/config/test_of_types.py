from __future__ import annotations

import pytest

from tox.config.of_type import ConfigConstantDefinition, ConfigDynamicDefinition


def test_config_constant_eq() -> None:
    val_1 = ConfigConstantDefinition(("key",), "description", "value")
    val_2 = ConfigConstantDefinition(("key",), "description", "value")
    assert val_1 == val_2


def test_config_dynamic_eq() -> None:
    def func(name: str) -> str:
        return name  # pragma: no cover  # untested error path

    val_1 = ConfigDynamicDefinition(("key",), "description", str, "default", post_process=func)
    val_2 = ConfigDynamicDefinition(("key",), "description", str, "default", post_process=func)
    assert val_1 == val_2


@pytest.mark.parametrize(
    "definition",
    [
        pytest.param(ConfigConstantDefinition(("key",), "description", "value"), id="constant"),
        pytest.param(ConfigDynamicDefinition(("key",), "description", str, "default"), id="dynamic"),
    ],
)
def test_config_definition_ne_returns_not_implemented_and_delegates(definition: object) -> None:
    class Other:  # ruff:ignore[eq-without-hash]  # unhashed test double
        def __init__(self) -> None:
            self.calls: list[str] = []

        def __ne__(self, other: object) -> bool:
            self.calls.append("ne")
            return other is definition

        def __eq__(self, other: object) -> bool:
            msg = "unexpected __eq__ call"
            raise AssertionError(msg)

    other = Other()
    assert (
        type(definition).__ne__(definition, "other")  # ruff:ignore[unnecessary-dunder-call]  # checks protocol
        is NotImplemented
    )
    assert definition != "other"
    assert (definition != other) is True
    assert other.calls == ["ne"]
