from __future__ import annotations

__lazy_modules__ = [
    f"{__spec__.parent}.api",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.discover",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

from .api import Source
from .discover import discover_source, find_source_in_directory

__all__ = [
    "Source",
    "discover_source",
    "find_source_in_directory",
]
