"""A client double that holds every request and answer to the installed engine client's models.

``engine_send`` hands the engine client a method id and a parameter mapping and trusts
it. A double that answers any method id with any parameters lets an operation pass while
the real engine refuses it. :class:`WireClient` validates each request against the
generated ``Method<Id>Params`` model, and each answer against the generated result model
when the client declares one, so an operation written against a method the engine does
not serve, or a shape the engine does not accept, fails here.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from typing import Any

import pytest
from pydantic import TypeAdapter

Serve = Callable[[dict[str, Any]], Any]


class WireClient:
    """Answer each served method from ``serve``; refuse a method the client lacks."""

    authenticated = True

    def __init__(self, serve: dict[str, Serve]) -> None:
        self.serve = serve
        self.calls: list[tuple[str, dict[str, Any], str | None]] = []

    def use_verified_context(self, _context: Any) -> Any:
        return contextlib.nullcontext()

    async def _send(
        self,
        method: str,
        params: dict[str, Any] | None,
        graph: str | None = None,
        *,
        idempotency_key: str | None = None,
    ) -> Any:
        from medulla.generated import METHOD_IDS, models

        assert method in METHOD_IDS, f"{method} is not a method id of the engine client"
        request = getattr(models, f"Method{method}Params", None)
        if request is None:
            assert not params, f"{method} takes no parameters"
        else:
            request.model_validate(params or {})
        self.calls.append((method, dict(params or {}), graph))
        answer = self.serve[method](dict(params or {}))
        result = getattr(models, f"{method}Result", None)
        if result is not None:
            TypeAdapter(result).validate_python(answer)
        return answer


def install(monkeypatch: pytest.MonkeyPatch, client: WireClient) -> WireClient:
    """Route ``engine_send`` to ``client`` without session verification."""

    async def graph(_context: Any) -> str:
        return "graph:test"

    monkeypatch.setattr("arbora.api.ops.engine_calls.caller_dispatch_graph", graph)
    return client


def context(
    client: WireClient,
    *,
    tenant: str = "tenant:one",
    principal: str = "principal:one",
    scopes: frozenset[str] = frozenset(),
    **extra: Any,
) -> Any:
    """An operation context whose engine client is ``client``."""
    from types import SimpleNamespace

    caller = SimpleNamespace(
        tenant=tenant,
        principal=principal,
        effective_scopes=scopes,
        engine_claims={
            "agent_id": "agent:one",
            "principal": principal,
            "tenant": tenant,
            "audience": "arbora",
            "policy_version": "p1",
            "scopes": [],
        },
    )
    return SimpleNamespace(
        caller=caller,
        client=client,
        idempotency_key="k",
        services={},
        **{"operation_services": None, **extra},
    )


def iri(value: str) -> dict[str, Any]:
    """An IRI term as the engine answers it."""
    return {"kind": "iri", "value": value, "datatype": None, "language": None}


def literal(
    value: str, *, datatype: str | None = None, language: str | None = None
) -> dict[str, Any]:
    """A literal term as the engine answers it."""
    return {
        "kind": "literal",
        "value": value,
        "datatype": datatype,
        "language": language,
    }


def sparql_table(
    variables: list[str], rows: list[list[dict[str, Any] | None]]
) -> dict[str, Any]:
    """A ``Sparql`` answer, held to the installed client's ``SparqlResult`` model."""
    from medulla.generated import models

    table = {"vars": variables, "rows": rows, "proofs": [], "spatial": []}
    models.SparqlResult.model_validate(table)
    return table


def applied(params: dict[str, Any]) -> dict[str, Any]:
    """The engine's answer to a committed change envelope draft, for a double to give.

    A draft whose content names an object without a policy never gets one.
    """
    from medulla.generated.models import ChangeEnvelopeApplied, ChangeEnvelopeDraft

    draft = params["draft"]
    ChangeEnvelopeDraft.model_validate(draft)
    governed = {policy["object_id"] for policy in draft.get("policies", ())}
    assert draft["content_version"]["object_id"] in governed
    answer = {
        "batch_id": draft["mutation"]["batch_id"],
        "content_version": draft["content_version"],
        "envelope_id": draft["envelope_id"],
        "outbox_count": 0,
        "projection_pending": False,
        "replayed": False,
    }
    ChangeEnvelopeApplied.model_validate(answer)
    return answer
