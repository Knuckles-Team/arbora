"""The caller-filtered tool subset of a routed run (ARBORA-A2A-R002.2.1).

The harness carries and enforces the subset: with ``HarnessConfig.action_space`` set to
``{"tool_subset": [...]}`` a task call outside the list refuses ``TOOL_NOT_ALLOWED``
before any tool runs. Arbora

* reads the routing decision's ``selected_tools`` from the durable WorkItem route,
* sets that carrier on the run plan (``plan_for_owner``'s sibling, read by ``decide_run``),
  never a list it computed itself, and
* never passes a subset through unenforced: the harness's ``action_space`` carrier is
  the only way a subset reaches a run (``ARBORA-A2A-R002.1``).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping, Sequence
from typing import Any

__all__ = [
    "plan_with_subset",
    "selected_tools_of",
    "with_tool_subset",
]


def with_tool_subset(plan: Any, subset: Sequence[str]) -> Any:
    """``plan`` with ``harness.action_space['tool_subset']`` set to ``subset``."""
    if not subset:
        return plan
    harness = plan.harness
    space = {**(harness.action_space or {}), "tool_subset": list(subset)}
    return dataclasses.replace(
        plan, harness=dataclasses.replace(harness, action_space=space)
    )


def selected_tools_of(item: Mapping[str, Any]) -> tuple[str, ...]:
    """The routing decision's selected tools, as the WorkItem recorded them."""
    route = (item.get("metadata") or {}).get("a2a_route") or {}
    tools = route.get("selectedTools") or route.get("selected_tools") or ()
    return tuple(str(tool) for tool in tools)


def plan_with_subset(plan: Any, owner: Any) -> Any:
    """``plan`` carrying the tool subset of the native run ``owner``, when it has one."""
    return with_tool_subset(plan, getattr(owner, "tool_subset", ()) or ())
