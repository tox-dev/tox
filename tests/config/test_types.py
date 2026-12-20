from __future__ import annotations

import pytest

from tox.config.types import Command, EnvList


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        pytest.param(["python"], ["python"], id="plain"),
        pytest.param(["-", "python"], ["-", "python"], id="ignore"),
        pytest.param(["!", "python"], ["!", "python"], id="invert"),
    ],
)
def test_command_raw_args(args: list[str], expected: list[str]) -> None:
    assert Command(args).raw_args == expected


def tests_command_repr() -> None:
    cmd = Command(["python", "-m", "pip", "list"])
    assert repr(cmd) == "Command(args=['python', '-m', 'pip', 'list'])"
    assert cmd.invert_exit_code is False
    assert cmd.ignore_exit_code is False


def tests_command_repr_ignore() -> None:
    cmd = Command(["-", "python", "-m", "pip", "list"])
    assert repr(cmd) == "Command(args=['-', 'python', '-m', 'pip', 'list'])"
    assert cmd.invert_exit_code is False
    assert cmd.ignore_exit_code is True


def tests_command_repr_invert() -> None:
    cmd = Command(["!", "python", "-m", "pip", "list"])
    assert repr(cmd) == "Command(args=['!', 'python', '-m', 'pip', 'list'])"
    assert cmd.invert_exit_code is True
    assert cmd.ignore_exit_code is False


def tests_command_eq() -> None:
    cmd_1 = Command(["python", "-m", "pip", "list"])
    cmd_2 = Command(["python", "-m", "pip", "list"])
    assert cmd_1 == cmd_2


def tests_command_ne() -> None:
    cmd_1 = Command(["python", "-m", "pip", "list"])
    cmd_2 = Command(["-", "python", "-m", "pip", "list"])
    cmd_3 = Command(["!", "python", "-m", "pip", "list"])
    assert cmd_1 != cmd_2
    assert cmd_2 != cmd_3


def tests_env_list_repr() -> None:
    env = EnvList(["py39", "py38"])
    assert repr(env) == "EnvList(['py39', 'py38'])"


def tests_env_list_eq() -> None:
    env_1 = EnvList(["py39", "py38"])
    env_2 = EnvList(["py39", "py38"])
    assert env_1 == env_2


def tests_env_list_ne() -> None:
    env_1 = EnvList(["py39", "py38"])
    env_2 = EnvList(["py38", "py39"])
    assert env_1 != env_2


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(Command(["python"]), id="command"),
        pytest.param(EnvList(["py312"]), id="env-list"),
    ],
)
def test_value_ne_returns_not_implemented_and_delegates(value: object) -> None:
    class Other:  # ruff:ignore[eq-without-hash]  # unhashed test double
        def __init__(self) -> None:
            self.calls: list[str] = []

        def __ne__(self, other: object) -> bool:
            self.calls.append("ne")
            return other is value

        def __eq__(self, other: object) -> bool:
            msg = "unexpected __eq__ call"
            raise AssertionError(msg)

    other = Other()
    assert type(value).__ne__(value, "other") is NotImplemented  # ruff:ignore[unnecessary-dunder-call]  # checks protocol
    assert value != "other"
    assert (value != other) is True
    assert other.calls == ["ne"]
