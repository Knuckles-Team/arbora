"""One function sends a call to a connected server (ARBORA-FLEET-R101.60).

It asks the deployment's switches directly before the call. A new line that calls a tool is
red here until it goes through that function, or until it is listed with what it calls.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import arbora

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.60")

ROOT = Path(arbora.__file__).parent
_CALLS = frozenset({"call_tool", "call_tool_mcp", "call_tool_request"})
THE_ONE = "fleet/child_send.py"
#: Each of these calls no server of the fleet, or a runtime that sends through the one.
OTHERS = {
    "fleet/proxied_calls.py": "the runtime of a child",
    "mcp_server/webui_mcp_delegation.py": "arbora's own tools",
    "mcp_server/backing/tools/intent_tools.py": "arbora's own tools",
    "mcp_server/backing/connector_surface.py": "arbora's own tools",
    "evals/adapters.py": "arbora's own door in the sandbox",
    "deployment/acceptance/runner.py": "arbora's own door from outside",
    "deployment/sandbox.py": "a fixture of the sandbox on this computer",
}
_ASKS_THE_ONE = {
    "fleet/proxied_calls.py",
    "fleet/child_resilience.py",
    "fleet/client_toolsets.py",
    "fleet_tool_call.py",
}


def _names(path: Path) -> list[str]:
    """What ``path`` calls, and what it hands on to be called."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    attributes = [n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)]
    calls = [n.func for n in ast.walk(tree) if isinstance(n, ast.Call)]
    return [*attributes, *(f.id for f in calls if isinstance(f, ast.Name))]


def _users(*wanted: str) -> dict[str, int]:
    found = {
        str(path.relative_to(ROOT)): sum(name in wanted for name in _names(path))
        for path in sorted(ROOT.rglob("*.py"))
    }
    return {path: count for path, count in found.items() if count}


def test_every_call_of_a_tool_goes_through_the_one_function() -> None:
    known = {**dict.fromkeys(OTHERS, 1), THE_ONE: 1}
    hook = {"fleet/client_toolsets.py": 1}  # the name of the toolset's own hook
    assert _users(*_CALLS) == {**known, **hook}


def test_the_ways_to_a_child_use_it() -> None:
    assert set(_users("send_to_child")) == _ASKS_THE_ONE


def test_a_raw_request_to_a_child_has_one_place() -> None:
    """The requests of tasks, resources and prompts; none of them runs a tool."""
    assert _users("send_request") == {"fleet/child_resilience.py": 1}
    named = ("CallToolRequest", "CallToolRequestParams")
    assert not [path for path in _users(*named) if path.startswith("fleet")]


def test_every_toolset_of_a_server_is_built_in_one_module() -> None:
    """There each one gets the rules of the fleet and the hook that judges its calls."""
    builders = ("MCPToolset", "load_mcp_toolsets", "FastMCPToolset", "MCPServerHTTP")
    assert set(_users(*builders)) == {"fleet/client_toolsets.py"}
