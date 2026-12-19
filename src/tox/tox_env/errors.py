"""Defines tox error types."""

from __future__ import annotations


class Recreate(Exception):  # ruff:ignore[exception-class-without-error-suffix]  # public API name
    """Recreate the tox environment."""


class Skip(Exception):  # ruff:ignore[exception-class-without-error-suffix]  # public API name
    """Skip this tox environment."""


class Fail(Exception):  # ruff:ignore[exception-class-without-error-suffix]  # public API name
    """Failed creating env."""


class RunnerUnavailable(Exception):  # ruff:ignore[exception-class-without-error-suffix]  # public API name
    """Runner for this environment is not available."""


__all__ = [
    "Fail",
    "Recreate",
    "RunnerUnavailable",
    "Skip",
]
