from __future__ import annotations

import pytest

from tox.config.of_type import ConfigConstantDefinition, ConfigDefinition, ConfigDynamicDefinition
from tox.config.types import Command, EnvList
from tox.session.env_select import CliEnv
from tox.util.typing_compat import override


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
        pytest.param(ConfigConstantDefinition(("key",), "description", "value"), id="constant"),
        pytest.param(ConfigDynamicDefinition(("key",), "description", str, "default"), id="dynamic"),
        pytest.param(CliEnv("py"), id="cli-env"),
    ],
)
def test_reflected_ne(value: Command | EnvList | ConfigDefinition[str] | CliEnv) -> None:
    class MatchesValue:
        @override
        def __ne__(self, other: object) -> bool:
            return other is not value

    assert (value != MatchesValue()) is False
