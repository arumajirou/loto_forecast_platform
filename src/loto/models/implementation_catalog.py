"""Backward-compatible import path for the expanded implementation inventory.

The implementation now lives in ``loto.models._implementation_catalog_core``.
This module re-exports every public name of that module so existing importers
keep working.
"""

from __future__ import annotations

from loto.models import _implementation_catalog_core as _core

globals().update({name: value for name, value in vars(_core).items() if not name.startswith("_")})

__all__ = [name for name in vars(_core) if not name.startswith("_")]
