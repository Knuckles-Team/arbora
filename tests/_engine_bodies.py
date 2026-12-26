"""The body of an engine request, built as the served client builds it."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from arbora.core.effect_left import EngineRequestInvalid


def require_body(build: Callable[..., Any], method: str, params: Any) -> None:
    """Refuse a body that ``build`` can not make as ``BoundClaimsClient`` does."""
    try:
        build(method, params)
    except ValueError as fault:
        raise EngineRequestInvalid(method, str(fault)) from fault
