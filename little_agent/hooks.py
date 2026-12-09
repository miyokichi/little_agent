"""Synchronous lifecycle hooks for the agent runtime."""

from collections.abc import Callable
from importlib import import_module
from typing import Any, Literal

HookEvent = Literal["run_start", "before_tool", "after_tool", "run_end"]
Hook = Callable[[HookEvent, dict[str, Any]], str | None]


def load_hook(spec: str) -> Hook:
    module, separator, name = spec.partition(":")
    if not separator or not module or not name.isidentifier():
        raise ValueError("LITTLE_AGENT_HOOK must be module:function")
    try:
        callback = getattr(import_module(module), name)
    except (ImportError, AttributeError) as exc:
        raise ValueError(f"Cannot load LITTLE_AGENT_HOOK {spec!r}: {exc}") from exc
    if not callable(callback):
        raise ValueError(f"LITTLE_AGENT_HOOK {spec!r} must be callable")
    return callback
