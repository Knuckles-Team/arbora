"""What a refusal of the engine says about a missing right (ARBORA-OPS-R009.4.1).

Arbora checks the right that an operation declares. The engine then checks its own, which
can be a different one. Its detail names that right; it is a fixed word of the engine and
holds no data, so the caller is told which one is missing.
"""

from __future__ import annotations

import re

from arbora.api.errors import EngineRefusal
from arbora.security.operation_result import OpError

_RIGHT = r"'([a-z][a-z0-9:_-]{1,63})'"
_SCOPE = re.compile(rf"lacks required scope {_RIGHT}")
#: The graph that all tenants share is open to the engine's operator only.
_ADMIN = re.compile(
    rf"lacks (admin capability required for {_RIGHT}|\w+ access to graph '__commons__')"
)
_LACKED = "engine_right"
_OPERATOR = "engine operator"
_ONLY_ARBORA = "only_arbora_itself_holds_this_right_at_the_engine"


def _only_arbora(scope: str) -> bool:
    """Whether the engine gives this right to its own operator and to no role."""
    return scope.startswith("admin:") or scope == "kg:admin"


def lacked_right(code: str, detail: str | None) -> dict[str, str]:
    """The right that this refusal misses, for :func:`engine_answer`; empty for any other."""
    if code != "ACCESS_DENIED":
        return {}
    if _ADMIN.search(detail or ""):
        return {_LACKED: _OPERATOR}
    scope = _SCOPE.search(detail or "")
    if scope is None:
        return {}
    return {_LACKED: _OPERATOR if _only_arbora(scope[1]) else scope[1]}


def engine_answer(refusal: EngineRefusal) -> OpError:
    """The caller's answer: the missing right by its name, else the engine's own code."""
    right = refusal.details.get(_LACKED)
    if right is None:
        return OpError(refusal.code, dict(refusal.details), source="engine")
    if right == _OPERATOR:
        return OpError("POLICY_DENIED", {"reason": _ONLY_ARBORA})
    return OpError("SCOPE_REQUIRED", {"missing_scopes": [right]})
