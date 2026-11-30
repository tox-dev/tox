from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Final

import pytest

from tox.execute.request import ExecuteRequest, StdinSource


def test_execute_request_raise_on_empty_cmd(os_env: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="cannot execute an empty command"):
        ExecuteRequest(cmd=[], cwd=Path().absolute(), env=os_env, stdin=StdinSource.OFF, run_id="")


def test_request_allow_star_is_none() -> None:
    request = ExecuteRequest(
        cmd=[sys.executable],
        cwd=Path.cwd(),
        env={"PATH": os.environ["PATH"]},
        stdin=StdinSource.OFF,
        run_id="run-id",
        allow=["*", "magic"],
    )
    assert request.allow is None


def test_shell_cmd_redacted_masks_secret_flag_value() -> None:
    request = ExecuteRequest(
        cmd=["pytest", "--token=hunter2", "tests"],
        cwd=Path.cwd(),
        env={},
        stdin=StdinSource.OFF,
        run_id="",
    )
    assert "hunter2" not in request.shell_cmd_redacted
    assert "--token=*******" in request.shell_cmd_redacted


def test_shell_cmd_redacted_masks_url_userinfo() -> None:
    request: Final[ExecuteRequest] = ExecuteRequest(
        cmd=["pip", "install", "demo-pkg @ https://user:pass@example.invalid/demo.whl"],
        cwd=Path.cwd(),
        env={},
        stdin=StdinSource.OFF,
        run_id="",
    )
    assert "https://*********@example.invalid/demo.whl" in request.shell_cmd_redacted
    assert "https://user:pass@example.invalid/demo.whl" in request.shell_cmd


def test_shell_cmd_unredacted_preserves_secret_value() -> None:
    request = ExecuteRequest(
        cmd=["pytest", "--token=hunter2"],
        cwd=Path.cwd(),
        env={},
        stdin=StdinSource.OFF,
        run_id="",
    )
    assert "hunter2" in request.shell_cmd


def test_shell_cmd_redacted_leaves_innocuous_args_alone() -> None:
    request = ExecuteRequest(
        cmd=["pytest", "-k", "test_token"],
        cwd=Path.cwd(),
        env={},
        stdin=StdinSource.OFF,
        run_id="",
    )
    assert request.shell_cmd_redacted == request.shell_cmd


def test_repr_masks_secret_flag_value() -> None:
    request: Final[ExecuteRequest] = ExecuteRequest(
        cmd=["pytest", "--token=hunter2"],
        cwd=Path.cwd(),
        env={},
        stdin=StdinSource.OFF,
        run_id="",
    )
    representation: Final[str] = repr(request)
    assert "hunter2" not in representation
    assert "--token=*******" in representation


@pytest.mark.parametrize(
    ("program", "masked"),
    [
        pytest.param(
            "migrate.sh --database=postgresql://app:hunter2@db.example.invalid/app",
            "***********@db.example.invalid",
            id="url-userinfo",
        ),
        pytest.param("--token=hunter2", "--token=*******", id="flag-after-cwd"),
    ],
)
def test_shell_cmd_redacted_masks_secret_in_program_below_cwd(tmp_path: Path, program: str, masked: str) -> None:
    request: Final[ExecuteRequest] = ExecuteRequest(
        cmd=[f"{tmp_path}{os.sep}{program}"],
        cwd=tmp_path,
        env={},
        stdin=StdinSource.OFF,
        run_id="",
    )
    assert "hunter2" not in request.shell_cmd_redacted
    assert masked in request.shell_cmd_redacted
