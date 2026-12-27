"""What an approval rule can cover, and the rule that stands there without an operator.

A rule covers one operation that changes something, the removals of one engine method, or
one tool of a connector (ARBORA-OPS-R918.43). A rule for anything else would have no effect,
so none is written. The rules themselves are changed under the rule of the ``operator``
role only, and the way on which a person decides has no rule at all: another choice there
would leave nobody who can take it back.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from arbora.api.invoke.action_class import CALLED_TOOL_OPERATION, JointClass
from arbora.api.invoke.approval_rules import OPERATOR_ROLE, default_rules
from arbora.api.invoke.hidden_removals import may_remove, removal_class

__all__ = [
    "RULE_OPERATIONS",
    "called_tool",
    "default_rule",
    "is_guarded",
    "operation_of",
    "replaced_rule",
    "rule_refusal",
]

RULE_OPERATIONS = frozenset({"approvals.rules.set", "approvals.rules.remove"})
#: A person decides, or ends the bypass, with these; a rule here would wait for itself.
_WAY_BACK = frozenset({"approvals.bypass.off", "approvals.decide"})
_CALL = f"{CALLED_TOOL_OPERATION}:"


def called_tool(kind: str) -> tuple[str, str] | None:
    """The server and the tool that ``kind`` names; the first colon ends the server."""
    if not kind.startswith(_CALL):
        return None
    server, _, tool = kind.removeprefix(_CALL).partition(":")
    return server, tool


def operation_of(kind: str, operations: Iterable[Any]) -> Any:
    """The operation that ``kind`` belongs to, or ``None``."""
    return next((op for op in operations if kind in _classes_of(op)), None)


def _classes_of(op: Any) -> tuple[str, ...]:
    if may_remove(op.id):
        return op.id, removal_class(op.id)
    return (op.id,)


def default_rule(
    tenant: str, kind: str, operations: Iterable[Any]
) -> tuple[str, dict[str, Any]] | None:
    """Arbora's own rule for ``kind`` as a node, or ``None`` when it has none."""
    rules = default_rules(tenant, operations)
    return next((r for r in rules if r[1]["approvalActionKind"] == kind), None)


def rule_refusal(kind: str, role: str, operations: Iterable[Any]) -> str:
    """Why no operator's rule with ``role`` can stand for ``kind``; empty when it can."""
    if kind in _WAY_BACK:
        return "rule_would_close_the_way_back"
    if kind in RULE_OPERATIONS and role != OPERATOR_ROLE:
        return "only_operators_decide_about_rules"
    return "" if _is_covered(kind, operations) else "no_rule_applies_to_this"


def _is_covered(kind: str, operations: Iterable[Any]) -> bool:
    called = called_tool(kind)
    if called is not None:
        return all(called)
    op = operation_of(kind, operations)
    return op is not None and op.effect.value != "read"


def replaced_rule(kind: str) -> str:
    """The key of the gate for a change that loosens ``kind``.

    It is the stored rule. Without one it is the built-in rule, never "no approval".
    """
    return JointClass("", kind, False, True, inner_built_in=True).key()


def is_guarded(kind: str, operations: Iterable[Any]) -> bool:
    """Whether ``kind`` asks a person before an operator says anything about it."""
    return called_tool(kind) is not None or bool(default_rule("", kind, operations))
