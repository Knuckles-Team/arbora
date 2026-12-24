"""Durable replay of catalog changes (ARBORA-FLEET-R022).

Each connector whose catalog an onboarding pass changes gets one ``CatalogDeltaReceipt``,
written into the engine in the same batch as the catalog triples (see
:mod:`arbora.fleet.catalog_write`). It keeps the digest of every item, so the next pass
can name the ones that changed. The engine holds the receipts; arbora holds none. :func:`replay_deltas` reads a tenant's receipts back in
``(generation, sequence)`` order and applies each once, so a reload rebuilds
the catalog from the engine alone.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, MutableSet
from dataclasses import dataclass
from typing import Any, Literal, cast

from scion_sdk.ontology_namespaces import module_namespace

CAT = module_namespace("catalog")
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
RECEIPT_CLASS = f"{CAT}CatalogDeltaReceipt"
_FIELDS = ("Tenant", "Generation", "Sequence", "Item", "Op", "Digest", "Items")

DeltaOp = Literal["upsert", "remove"]
Triple = tuple[str, str, "str | tuple[str]"]


class CatalogReplayRefused(Exception):
    """A replay refused with one typed code and applied nothing past it."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass(frozen=True, slots=True)
class CatalogDeltaReceipt:
    """One change of one connector's catalog.

    ``items`` is the sorted list of (item, digest) that the connector has after the change
    and ``digest`` the digest over that list. A removed connector has no items.
    """

    tenant: str
    generation: int
    sequence: int
    item_id: str
    op: DeltaOp
    items: tuple[tuple[str, str], ...]

    @property
    def digest(self) -> str:
        return hashlib.sha256(_encoded(self.items).encode()).hexdigest()

    @property
    def key(self) -> tuple[str, int, int, str]:
        return (self.tenant, self.generation, self.sequence, self.item_id)

    def iri(self) -> str:
        from urllib.parse import quote

        tenant, item = quote(self.tenant, safe=""), quote(self.item_id, safe="")
        return f"urn:arbora:catalog-delta:{tenant}:{self.generation}:{self.sequence}:{item}"

    def triples(self) -> list[Triple]:
        node = self.iri()
        values = (
            self.tenant,
            str(self.generation),
            str(self.sequence),
            self.item_id,
            self.op,
            self.digest,
            _encoded(self.items),
        )
        out: list[Triple] = [(node, RDF_TYPE, RECEIPT_CLASS)]
        out += [
            (node, f"{CAT}delta{name}", (value,))
            for name, value in zip(_FIELDS, values, strict=True)
        ]
        return out


def _encoded(items: Iterable[tuple[str, str]]) -> str:
    return json.dumps(sorted(items), separators=(",", ":"))


def receipt_query(tenant: str) -> str:
    """The SPARQL read of one tenant's receipts."""
    escaped = tenant.replace("\\", "\\\\").replace('"', '\\"')
    columns = " ".join(f"?{name.lower()}" for name in _FIELDS)
    patterns = " ".join(f"?r <{CAT}delta{name}> ?{name.lower()} ." for name in _FIELDS)
    return (
        f"SELECT {columns} WHERE {{ ?r a <{RECEIPT_CLASS}> . {patterns} "
        f'FILTER(?tenant = "{escaped}") }}'
    )


def _value(term: Any) -> str:
    return str(term["value"] if isinstance(term, Mapping) else term)


def _pairs(items: str) -> tuple[tuple[str, str], ...]:
    return tuple((str(name), str(value)) for name, value in json.loads(items))


def _receipt(row: Iterable[Any]) -> CatalogDeltaReceipt:
    tenant, generation, sequence, item, op, digest, items = map(_value, row)
    receipt = CatalogDeltaReceipt(
        tenant,
        int(generation),
        int(sequence),
        item,
        cast(DeltaOp, op),
        _pairs(items),
    )
    if receipt.digest != digest:
        raise CatalogReplayRefused("CATALOG_REPLAY_DIGEST_MISMATCH", item)
    return receipt


def receipts_from_rows(rows: Iterable[Iterable[Any]]) -> list[CatalogDeltaReceipt]:
    """Decode SPARQL rows into receipts, ordered by ``(generation, sequence)``."""
    return sorted(
        map(_receipt, rows), key=lambda r: (r.generation, r.sequence, r.item_id)
    )


def next_position(receipts: Iterable[CatalogDeltaReceipt]) -> tuple[int, int]:
    """The ``(generation, sequence)`` the next receipt takes."""
    last = max(
        ((r.generation, r.sequence) for r in receipts),
        default=(1, 0),
    )
    return last[0], last[1] + 1


def changed_items(
    prior: Mapping[str, str], current: Mapping[str, str]
) -> dict[str, DeltaOp]:
    """What a change does to each item; an unchanged item is not named."""
    ops: dict[str, DeltaOp] = {
        item: "upsert"
        for item, digest in sorted(current.items())
        if prior.get(item) != digest
    }
    return ops | {item: "remove" for item in sorted(prior) if item not in current}


def _check_gaps(receipts: list[CatalogDeltaReceipt]) -> None:
    last: dict[int, int] = {}
    for receipt in receipts:
        previous = last.get(receipt.generation, 0)
        if receipt.sequence != previous + 1:
            raise CatalogReplayRefused(
                "CATALOG_REPLAY_GAP",
                f"generation {receipt.generation} expected sequence {previous + 1}",
            )
        last[receipt.generation] = receipt.sequence


def replay_deltas(
    receipts: Iterable[CatalogDeltaReceipt],
    *,
    state: dict[str, dict[str, str]],
    applied: MutableSet[tuple[str, int, int, str]],
) -> int:
    """Apply each receipt once to ``state``; return how many were applied.

    ``state`` maps a connector to the digest of each of its items. A key already in
    ``applied`` is skipped, so a second replay is a no-op. A gap in the
    sequence refuses ``CATALOG_REPLAY_GAP``.
    """
    ordered = sorted(receipts, key=lambda r: (r.generation, r.sequence, r.item_id))
    _check_gaps(ordered)
    count = 0
    for receipt in ordered:
        if receipt.key in applied:
            continue
        if receipt.op == "upsert":
            state[receipt.item_id] = dict(receipt.items)
        else:
            state.pop(receipt.item_id, None)
        applied.add(receipt.key)
        count += 1
    return count


async def read_receipts(
    client: Any, graph: str, tenant: str
) -> list[CatalogDeltaReceipt]:
    """The tenant's stored receipts, in replay order."""
    from medulla.generated.reasoning import send_sparql

    result = await send_sparql(client, {"query": receipt_query(tenant)}, graph)
    payload = getattr(result, "payload", result)
    rows = payload.get("rows", []) if isinstance(payload, Mapping) else []
    return receipts_from_rows(rows)


__all__ = [
    "CatalogDeltaReceipt",
    "CatalogReplayRefused",
    "changed_items",
    "next_position",
    "read_receipts",
    "receipt_query",
    "receipts_from_rows",
    "replay_deltas",
]
