"""Lazy runtime adapters used by the FastAPI composition root.

Pure policy modules can be imported without creating application data files or
starting a scheduler.  The proxy resolves its concrete dependency on first
use, while tests and compatibility callers can still replace the public main
module attributes with explicit fakes or managers.
"""

from __future__ import annotations

from typing import Any, Callable, Optional


class RuntimeProxy:
    """Resolve one runtime dependency lazily and transparently."""

    def __init__(self, factory: Callable[[], Any]) -> None:
        object.__setattr__(self, "_factory", factory)
        object.__setattr__(self, "_value", None)

    def resolve(self) -> Any:
        value = object.__getattribute__(self, "_value")
        if value is None:
            value = object.__getattribute__(self, "_factory")()
            object.__setattr__(self, "_value", value)
        return value

    def __getattr__(self, name: str) -> Any:
        return getattr(self.resolve(), name)

    def __repr__(self) -> str:
        value = object.__getattribute__(self, "_value")
        return f"RuntimeProxy({value!r})"
