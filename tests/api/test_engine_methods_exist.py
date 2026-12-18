"""Every engine method arbora names in a send is a method id of the installed client (ARBORA-FLEET-R134)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2] / "arbora"
#: Senders whose second positional argument is the engine method id.
SENDERS = frozenset(
    {
        "engine_send",
        "engine_send_as_process",
        "engine_send_on",
        "engine_graph_op",
        "send_on_client",
        "send_by_id",
    }
)


def _named_methods() -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for path in sorted(ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or len(node.args) < 2:
                continue
            func = node.func
            name = (
                func.attr
                if isinstance(func, ast.Attribute)
                else getattr(func, "id", "")
            )
            literal = node.args[1]
            if name in SENDERS and isinstance(literal, ast.Constant):
                if isinstance(literal.value, str):
                    where = f"{path.relative_to(ROOT.parent)}:{node.lineno}"
                    found.setdefault(literal.value, []).append(where)
    return found


@pytest.mark.spec("ARBORA-FLEET-R134")
def test_every_method_arbora_sends_is_served_by_the_client() -> None:
    from medulla.generated import METHOD_IDS

    named = _named_methods()
    assert "StreamPublish" in named  # the scan sees the sends it guards
    missing = {m: sites for m, sites in named.items() if m not in METHOD_IDS}
    assert missing == {}
