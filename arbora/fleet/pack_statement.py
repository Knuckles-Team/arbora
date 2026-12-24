"""What arbora states about a connector beside its pack (ARBORA-FLEET-R041.17).

The engine derives the catalog of a connector from the pack it holds. Arbora adds what a pack
can not know: the graph of the catalog, the version of the running server and the receipt
under which its definitions were admitted. One request carries the statements of any number of
connectors, and each has its own outcome.
"""

from __future__ import annotations

import time
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any

from arbora.api.domain.fleet.definitions import canonical_digest
from arbora.fleet.catalog_graph import _body, _json, _kind, to_ntriples
from arbora.fleet.definition_admission import receipt_triples, schema_changed
from arbora.fleet.onboarding_steps import CATALOG_STEP, OnboardingStepRefused

__all__ = [
    "catalog_fault",
    "describe_packs",
    "evidence_digest",
    "is_described",
    "pack_tools",
    "record_decisions",
    "statement_of",
    "tool_differences",
]


def pack_tools(pack: Any) -> list[dict[str, Any]]:
    """The name and the description of each tool of a pack, as its server lists them."""
    entries = [entry for entry in pack.archive.entries if _kind(entry) == "tool"]
    return [
        {
            "name": entry.name,
            "description": _json(_body(pack, entry)).get("description") or "",
        }
        for entry in entries
    ]


def tool_differences(pack: Any, served: Collection[str]) -> tuple[dict[str, Any], ...]:
    """The tools that only the pack or only the running server has, by name."""
    names = {tool["name"] for tool in pack_tools(pack)}
    return tuple(
        {"tool": name, "served": name in served}
        for name in sorted(names.symmetric_difference(served))
    )


def evidence_digest(
    tenant: str,
    connector: str,
    version: str,
    receipts: Iterable[Any],
    differences: Iterable[Mapping[str, Any]] = (),
) -> str:
    """The digest over what was admitted; the same content gives the same digest."""
    admitted = sorted(
        (r.definition_key, r.new_version, r.new_schema_digest) for r in receipts
    )
    return canonical_digest(
        {
            "tenant": tenant,
            "producer_id": connector,
            "server_version": version,
            "definitions": admitted,
            "differences": list(differences),
        }
    )


def is_described(held: Any, evidence: str) -> bool:
    """Whether the engine has exactly this statement about the pack that it holds."""
    return (
        getattr(held, "catalog", "undescribed") != "undescribed"
        and getattr(held, "evidence_digest", None) == evidence
    )


def catalog_fault(held: Any) -> dict[str, str]:
    """Why the engine has not written the catalog yet, when its last try failed."""
    code = getattr(held, "failed_attempt", None)
    return {"catalog_error": str(code)} if held.catalog == "waiting" and code else {}


def statement_of(
    connector: str,
    *,
    pack_digest: str,
    version: str,
    evidence: str,
    differences: Iterable[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """The statement about one connector.

    The owner is left out: arbora knows none that the pack does not declare, and the
    process that imports a pack does not own its tools.
    """
    return {
        "connector": connector,
        "pack_digest": pack_digest,
        "server_version": version,
        "differences": list(differences),
        "receipt": {
            "receipt_id": f"urn:arbora:definition-admission:{evidence}",
            "evidence_digest": evidence,
            "admitted_at_ms": int(time.time() * 1000),
        },
    }


async def describe_packs(
    client: Any, *, tenant: str, graph: str, statements: Sequence[Mapping[str, Any]]
) -> dict[str, Exception]:
    """State them all at once; return the refusal of each connector that has one."""
    from medulla.generated.connector_pack import ConnectorPackDescribeRequest
    from medulla.generated.storage import send_connector_pack_describe

    from arbora.semantic_provisioning import shell_context

    if not statements:
        return {}
    key = f"fleet-catalog:{canonical_digest([graph, list(statements)])}"
    request = ConnectorPackDescribeRequest.model_validate(
        {
            "context": shell_context(tenant, key).model_dump(),
            "graph": graph,
            "statements": list(statements),
        }
    )
    answer = await send_connector_pack_describe(
        client, request, graph, idempotency_key=key
    )
    return {
        outcome.connector: OnboardingStepRefused(
            CATALOG_STEP, outcome.code, outcome.detail
        )
        for outcome in answer.outcomes
        if outcome.outcome == "refused"
    }


async def record_decisions(client: Any, graph: str, receipts: Iterable[Any]) -> None:
    """Write the receipt of each definition that replaced another one (R002.7)."""
    from medulla.generated.graph import send_add_triples

    triples = [t for r in receipts if schema_changed(r) for t in receipt_triples(r)]
    if triples:
        body = to_ntriples(triples)
        await send_add_triples(
            client,
            {"ntriples": body},
            graph,
            idempotency_key=f"definition-receipts:{canonical_digest(body)}",
        )
