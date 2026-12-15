"""Extra CLI subcommands, one module each.

Every `skywan/cli_ext/<name>.py` may define `register(subparsers, common)`, where
`common` adds the shared config/capture arguments to a new subparser. Modules are
discovered at import time, so a new feature only adds a file here.
"""
from __future__ import annotations

import importlib
import pkgutil

__all__ = ["register_extensions"]


def register_extensions(subparsers, common) -> list[str]:
    """Register every cli_ext module that has `register`. Returns their names."""
    added: list[str] = []
    for mod in pkgutil.iter_modules(__path__):
        if mod.name.startswith("_"):
            continue
        try:
            module = importlib.import_module(f"{__name__}.{mod.name}")
        except ImportError:  # optional dependency missing: the feature stays hidden
            continue
        register = getattr(module, "register", None)
        if callable(register):
            register(subparsers, common)
            added.append(mod.name)
    return added
