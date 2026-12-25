from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from tox.pytest import ToxProjectCreator


@pytest.mark.parametrize(
    ("key", "value"),
    [
        pytest.param("suicide_timeout", "-1", id="suicide-negative"),
        pytest.param("interrupt_timeout", "nan", id="interrupt-nan"),
        pytest.param("terminate_timeout", "-0.5", id="terminate-negative"),
    ],
)
def test_timeout_must_be_zero_or_more(tox_project: ToxProjectCreator, key: str, value: str) -> None:
    proj = tox_project({
        "tox.toml": f"""\
[env_run_base]
package = "skip"
{key} = {value}
commands = [["python", "-c", "from pathlib import Path; Path('ran').touch()"]]
"""
    })
    result = proj.run("r", "-e", "py")
    result.assert_failed()
    assert f"{key} must be 0 or more, got {float(value)}" in result.out
    assert not (proj.path / "ran").exists()
