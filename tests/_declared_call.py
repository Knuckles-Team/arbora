"""Whether a call of an operation has the parameters that the operation declares.

A test that stands in for the invoke pipeline asks here first. A stand-in that takes any
parameters hides a call that the real pipeline refuses.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora.api.invoke.steps import validate_params
from arbora.api.ops.registry_factory import served_registry
from arbora.security.operation_result import OpError

__all__ = ["require_declared"]


def require_declared(op_id: str, params: Mapping[str, Any]) -> None:
    """Judge ``params`` as the pipeline does: unknown, missing and wrong ones fail."""
    judged = validate_params(served_registry().get(op_id), params)
    assert not isinstance(judged, OpError), (op_id, judged)
