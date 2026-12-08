"""The engine code-intelligence reads are served read-only and listed by ``find``.

ARBORA-OPS-R987: every ``Code*``/``Impact*`` engine method arrives as one
generated ``eg.<domain>.<Method>`` operation whose verb comes from the engine
policy, and arbora adds no operation of its own for a code question. The
fixture catalog mirrors the engine's served methods (scopes and domain per the
engine policy, which is authoritative); the pinned wheel does not carry them
yet, so the real registry lists none of them and the exempted composed read
``code.context.read`` is the only code operation it holds.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from arbora.api.mcp.discovery import find_visible
from arbora.api.mcp.resolve import IntentResolver
from arbora.api.policy import PolicyGate
from arbora.api.registry import Effect, Registry, Verb
from arbora.api.registry.eg_binding import load_eg_bindings
from tests.api._catalog import catalog, method_row, scope_row

pytestmark = pytest.mark.spec("ARBORA-OPS-R987")

#: The engine's served code-intelligence reads, with the engine policy's own
#: scope per method (the engine policy is authoritative over the row's claim
#: that every method is ``node:read``).
CODE_METHODS: tuple[tuple[str, str], ...] = (
    ("CodeContext", "query:retrieval"),
    ("CodeNavigation", "node:read"),
    ("CodeHealthSweep", "query:retrieval"),
    ("Diagnose", "query:retrieval"),
    ("ImpactOfChange", "node:read"),
)
GENERATED = tuple(f"eg.query.{method}" for method, _ in CODE_METHODS)


@dataclass
class Caller:
    principal: str = "person"
    tenant: str = "tenant-one"
    principal_kind: str = "human"
    delegated: bool = False
    authenticated: bool = True
    effective_scopes: frozenset[str] = frozenset(
        {"mcp:discover", "query:retrieval", "node:read"}
    )
    policy_revision: str = "rev-one"
    request_id: str = "request-one"


def _future_catalog() -> dict[str, Any]:
    """The engine catalog once the pinned wheel carries the code reads."""
    return catalog(
        (method_row(method, scope, domain="query") for method, scope in CODE_METHODS),
        (
            scope_row("query:retrieval", "domain"),
            scope_row("node:read", "domain"),
        ),
    )


@pytest.mark.spec("ARBORA-OPS-R987")
def test_code_methods_are_read_only_and_found_by_intent(tmp_path: Path) -> None:
    document = _future_catalog()
    exclusions = tmp_path / "exclusions.yaml"
    exclusions.write_text("exclusions: []\n")
    ops = load_eg_bindings(catalog=document, exclusions_path=exclusions)

    # One generated operation per engine method, under the engine's domain,
    # with the verb the engine policy gives: these are reads, so ``ask``.
    assert {op.id for op in ops} == set(GENERATED) and len(ops) == len(GENERATED)
    by_id = {op.id: op for op in ops}
    for method, scope in CODE_METHODS:
        op = by_id[f"eg.query.{method}"]
        assert op.verb is Verb.ASK
        assert op.effect is Effect.READ
        assert op.scopes == frozenset({scope})
    # The row's rule: a new engine method whose name starts with ``Code`` or
    # ``Impact`` and whose verb is not ``ask`` fails this test.
    assert all(
        op.verb is Verb.ASK
        for op in ops
        if op.id.rsplit(".", 1)[1].startswith(("Code", "Impact"))
    )

    # ``find`` lists them for a code question.
    registry = Registry(ops, catalog=document)

    async def found(intent: str) -> set[str]:
        answer = await find_visible(
            registry=registry,
            caller=Caller(),
            policy_gate=PolicyGate("none"),
            resolver=IntentResolver(),
            fleet_search=None,
            budget_s=5.0,
            intent=intent,
        )
        return {str(item.get("id") or item["op"]) for item in answer["items"]}

    assert asyncio.run(found("callers of a symbol")) >= set(GENERATED)
    assert asyncio.run(found("impact of a change")) >= set(GENERATED)

    # Arbora adds no per-question operation of its own: the pinned registry
    # holds none of the five while the wheel lacks them, and the exempted
    # composed read stays. (DEVIATION: the row also asks for a
    # ``pending_engine_scopes.yaml`` entry for ``ImpactOfChange``; its scope
    # ``node:read`` is already in the pinned catalog, and the rot test
    # ``test_no_listed_scope_is_in_the_pinned_catalog`` forbids listing it,
    # so the entry would break the gate the row's own mechanism depends on.)
    from arbora.api.ops.registry_factory import get_registry

    pinned = get_registry()
    assert all(pinned.get(op_id) is None for op_id in GENERATED)
    assert pinned.get("code.context.read") is not None
    assert not any(
        op.id.rsplit(".", 1)[1].startswith(("Code", "Impact"))
        for op in pinned
        if op.id.startswith("eg.")
    )
