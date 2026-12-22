"""Free core tool declarations.

Each module declares its ToolSpecs (name, presets, description). Handlers are
None until their milestone (M1: run/inspect/patch; M2: history) — the registry
and preset gates are fully tested in M0 regardless.
"""

from __future__ import annotations

from ..plugins import ToolSpec
from . import history, inspect, patch, run


def core_specs() -> list[ToolSpec]:
    """All Free MIT-core tool specs, in stable order."""
    return [*inspect.specs(), *patch.specs(), *run.specs(), *history.specs()]


__all__ = ["core_specs", "history", "inspect", "patch", "run"]