"""Third-party imports that fail with one line naming the module and the interpreter."""

from __future__ import annotations

import importlib
import sys
from types import ModuleType


def missing_module_message(module: str | None) -> str:
    return (
        f"harness_press: Python module {module!r} is not installed for {sys.executable} "
        "(install it for that interpreter, or set HARNESS_PRESS_PYTHON to one that has it)"
    )


def require(module: str) -> ModuleType:
    """Import a third-party module, exiting with a one-line message when it is absent."""
    try:
        return importlib.import_module(module)
    except ModuleNotFoundError as exc:
        raise SystemExit(missing_module_message(exc.name or module)) from None
