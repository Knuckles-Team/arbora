"""What a refusal of the engine says about a missing right (ARBORA-OPS-R009.4.1).

Arbora checks the right that an operation declares. The engine then checks its own, which
can be a different one. Its detail names that right; it is a fixed word of the engine and
holds no data, so the caller is told which one is missing.
"""

from __future__ import annotations

import re

from arbora.api.errors import EngineRefusal
from arbora.security.operation_result import OpError

_SCOPE = re.compile(r"lacks required scope '([a-z][a-z0-9:_-]{1,63})'")
#: The graph that all tenants share, and what has no owner for each row, are open to an
#: administrator of the engine only.
_ADMIN = re.compile(
    r"lacks (admin capability required for|\w+ access to graph '__commons__')"
    r"|requires kg:admin|under active RLS"
)
_LACKED = "engine_right"
_ADMIN_GRANT = "admin grant"
#: No right of a token stands for this grant, so ``missing_scopes`` can not name it.
_NEEDS_GRANT = "needs_an_admin_grant_in_the_engine"


def lacked_right(code: str, detail: str | None) -> dict[str, str]:
    """The right that this refusal misses, for :func:`engine_answer`; empty for any other."""
    if code != "ACCESS_DENIED":
        return {}
    if _ADMIN.search(detail or ""):
        return {_LACKED: _ADMIN_GRANT}
    scope = _SCOPE.search(detail or "")
    return {_LACKED: scope[1]} if scope else {}


def engine_answer(refusal: EngineRefusal) -> OpError:
    """The caller's answer: the missing right by its name, else the engine's own code."""
    right = refusal.details.get(_LACKED)
    if right is None:
        return OpError(refusal.code, dict(refusal.details), source="engine")
    if right == _ADMIN_GRANT:
        return OpError("POLICY_DENIED", {"reason": _NEEDS_GRANT})
    return OpError("SCOPE_REQUIRED", {"missing_scopes": [right]})
