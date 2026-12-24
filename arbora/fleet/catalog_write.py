"""Write the catalogs of a whole fleet with few engine requests (ARBORA-FLEET-R041.17.4).

What a connector serves becomes triples in :mod:`arbora.fleet.catalog_graph`. This module
compares them with what the engine holds and sends only what changed: the receipts are read
once for all connectors, and whole connectors share a change envelope up to the batch bound
of the engine. An envelope is one commit: what a changed connector replaces leaves as the new
values arrive, so no reader sees a node without them (ARBORA-FLEET-R041.25). The engine judges
the rows an envelope touches, so a write costs what it carries, however large the graph is.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, unquote

from arbora.core.environment import read_env
from arbora.core.turns import in_turn, turns_of
from arbora.fleet.catalog_graph import (
    CAT,
    CP,
    KG,
    OWL_CLASS,
    RDF_TYPE,
    RDFS_COMMENT,
    RDFS_LABEL,
    Triple,
    catalog_triples,
    connector_iri,
    enrichment_triples,
    is_iri,
    item_digests,
    to_ntriples,
)
from arbora.fleet.catalog_replay import (
    CatalogDeltaReceipt,
    DeltaOp,
    changed_items,
    next_position,
    read_receipts,
    replay_deltas,
)
from arbora.security.material_policy import policy_proof
from arbora.semantic_content import ImportTerms

logger = logging.getLogger(__name__)

__all__ = ["CatalogLedger", "CatalogWrite"]

#: How many items one read of stored nodes names.
_ITEMS_AT_ONCE = 100
#: The values of a catalog node beside its own vocabulary.
_LABELS = frozenset({RDFS_LABEL, RDFS_COMMENT})
#: Links that the engine writes about the same nodes.
_SHARED = frozenset({f"{CAT}lineageTo", f"{CAT}definesAsset"})
#: A change receipt: its type and its seven fields.
_RECEIPT_TRIPLES = 8


@dataclass(frozen=True, slots=True)
class CatalogWrite:
    """The catalog of one connector, ready to be written."""

    connector: str
    triples: list[Triple]
    #: Stored with the catalog, so an interrupted pass writes both again.
    receipts: list[Triple] = field(default_factory=list)

    @classmethod
    def of(
        cls,
        connector: str,
        pack: Any,
        *,
        version: str | None = None,
        receipts: Iterable[Triple] = (),
        others: Collection[str] = (),
    ) -> CatalogWrite:
        base = catalog_triples(connector, pack, others=others)
        extra = enrichment_triples(connector, pack, base, version=version)
        write = cls(connector, base + extra, list(receipts))
        # An unsafe name in the declaration refuses this connector, not its group.
        to_ntriples([*write.triples, *write.receipts])
        return write

    def whole(self) -> str:
        """The digest of the whole set."""
        lines = sorted(to_ntriples(self.triples).splitlines(keepends=True))
        return hashlib.sha256("".join(lines).encode()).hexdigest()

    def digests(self) -> dict[str, str]:
        """The digest of each item, and one over the whole set for the connector.

        The second one notices a change that no served definition shows, such as another
        owner or a triple that this version of arbora writes for the first time.
        """
        return item_digests(self.triples) | {
            connector_iri(self.connector): self.whole()
        }


@dataclass(slots=True)
class _Known:
    """What the receipts of a tenant say, kept in step with what this pass writes."""

    tenant: str
    position: tuple[int, int]
    #: Per connector node the digest of each of its items.
    state: dict[str, dict[str, str]]

    def changes(self, write: CatalogWrite) -> dict[str, DeltaOp]:
        """The items of this connector that change."""
        prior = self.state.get(connector_iri(write.connector), {})
        return changed_items(prior, write.digests())

    def advance(self, write: CatalogWrite) -> CatalogDeltaReceipt:
        """Take this connector's items over; return the receipt of the change."""
        node, items = connector_iri(write.connector), write.digests()
        receipt = CatalogDeltaReceipt(
            self.tenant, *self.position, node, "upsert", tuple(sorted(items.items()))
        )
        self.position = next_position([receipt])
        self.state[node] = items
        return receipt


async def _known(client: Any, graph: str, tenant: str) -> _Known:
    receipts = await read_receipts(client, graph, tenant)
    state: dict[str, dict[str, str]] = {}
    replay_deltas(receipts, state=state, applied=set())
    return _Known(tenant, next_position(receipts), _owned_state(state))


def _owned_state(state: Mapping[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    owned = {node: _owned(node, items) for node, items in state.items()}
    return {node: items for node, items in owned.items() if items}


def _connector_of(node: str) -> str:
    return unquote(node.removeprefix("urn:arbora:connector:"))


def _asset_prefix(node: str) -> str:
    """What the name of every asset of this connector starts with."""
    return node.replace("urn:arbora:connector:", "urn:arbora:asset:", 1) + ":"


def _owned(node: str, items: Mapping[str, str]) -> dict[str, str]:
    """The items that belong to this connector.

    A receipt is an ordinary record, so one that names a foreign node counts for
    nothing: arbora would take that node out with its own rights.
    """
    name = _connector_of(node)
    ours = node == connector_iri(name)
    kept = {
        item: digest
        for item, digest in items.items()
        if ours
        and is_iri(item)
        and (item == node or item.startswith(_asset_prefix(node)))
    }
    if len(kept) < len(items):
        logger.warning(
            "a catalog receipt of %.200r names %d items that are not its own",
            node,
            len(items) - len(kept),
        )
    return kept


class CatalogLedger:
    """The recorded catalog of one tenant: read once, then kept in step with the writes.

    A read of the receipts costs what the graph holds, and after a write it costs the engine
    a new visible copy of the graph. So a pass reads before its first write and not again.
    """

    def __init__(self, client: Any, graph: str, tenant: str) -> None:
        self._client = client
        self._graph = graph
        self._tenant = tenant
        self._known: _Known | None = None
        self._turn = turns_of(client).catalog
        #: The connectors whose catalog the engine held at the last look.
        self.names: frozenset[str] = frozenset()

    async def snapshot(self) -> None:
        """Read what the engine holds; call it before the first write of a pass."""
        async with in_turn(self._turn):
            self._known = await self._read()

    async def _read(self) -> _Known:
        known = await _known(self._client, self._graph, self._tenant)
        self.names = frozenset(map(_connector_of, known.state))
        return known

    async def write(self, writes: Sequence[CatalogWrite]) -> dict[str, Exception]:
        """Write what changed; return the connectors whose catalog is not written.

        A connector without a change sends nothing. A refusal keeps no other connector
        from being written.
        """
        async with in_turn(self._turn):
            known = self._known or await self._read()
            self._known = (
                None  # after a lost answer only the engine knows what is stored
            )
            changes = {w.connector: known.changes(w) for w in writes}
            changed = [write for write in writes if changes[write.connector]]
            prior = [w for w in changed if connector_iri(w.connector) in known.state]
            outdated = await _outdated(self._client, self._graph, known, prior)
            store = _Store(self._client, self._graph, known, outdated)
            for group in _requests(changed, batch_max_triples()):
                await store.write(group)
            self._known = store.known if store.certain else None
        return store.failed


async def _outdated(
    client: Any, graph: str, known: _Known, writes: Sequence[CatalogWrite]
) -> dict[str, list[Triple]]:
    """What the engine holds and the packs no longer say, by connector.

    An added value stands beside the old one, and a value that nobody names any more
    would stay. So the recorded nodes of each changed connector are read. A first start
    has none and asks nothing.
    """
    found: dict[str, list[Triple]] = {}
    of_item = {
        item: write
        for write in writes
        for item in known.state[connector_iri(write.connector)]
    }
    new = {write.connector: _New(write) for write in writes}
    for item, triple in await _stored(client, graph, list(of_item)):
        connector = of_item[item].connector
        if new[connector].replaces(item, triple):
            found.setdefault(connector, []).append(triple)
    return found


class _New:
    """The catalog that a connector has now, beside what is stored of it."""

    def __init__(self, write: CatalogWrite) -> None:
        self.triples = set(write.triples)
        self.items = write.digests().keys()
        self.node = connector_iri(write.connector)
        self.asset = _asset_prefix(self.node)

    def replaces(self, item: str, triple: Triple) -> bool:
        """Whether a stored triple is to go.

        A departed item takes its attachments along. Of the others only the values go
        that a catalog alone writes: the engine and other packs link to them as well.
        """
        subject, predicate, _value = triple
        if triple in self.triples:
            return False
        if item not in self.items:
            return self._leaves_with(item, subject)
        ours = predicate in _LABELS or predicate.startswith((CAT, CP))
        if subject == item:
            return ours and predicate not in _SHARED
        return self._attached(subject) and (ours or predicate == RDF_TYPE)

    def _leaves_with(self, item: str, subject: str) -> bool:
        return subject == item or self._attached(subject)

    def _attached(self, subject: str) -> bool:
        """Whether this connector's catalog writes the node: a steward, or an edge from it."""
        kind, _, rest = subject.removeprefix("urn:arbora:").partition(":")
        if kind == "steward":
            return f"urn:arbora:asset:{rest}".startswith(self.asset)
        source = unquote(rest.partition(":")[2].partition(":to:")[0])
        return kind == "lineage" and (
            source == self.node or source.startswith(self.asset)
        )


def _envelope(
    graph: str, removed: Sequence[Triple], added: Sequence[str]
) -> dict[str, Any]:
    """One change envelope: the outdated triples leave and the new ones arrive."""
    steps = [("RemoveTriples", to_ntriples(removed))] if removed else []
    steps += [("AddTriples", body) for body in added]
    operations = [
        {
            "ordinal": ordinal,
            "surface": "graph",
            "domain": "graph_rows",
            "method": {"method": method, "params": {"ntriples": body}},
        }
        for ordinal, (method, body) in enumerate(steps)
    ]
    # The receipts in the body carry their position, so the name stands for this write alone.
    digest = hashlib.sha256(json.dumps([graph, operations]).encode()).hexdigest()
    name = f"fleet-catalog:{digest}"
    return {
        "schema_version": 1,
        "envelope_id": name,
        "content_version": {
            "object_id": name,
            "digest": digest,
            "digest_algorithm": "sha256",
            "source_version": {"kind": "sequence", "value": 1},
        },
        "privacy": {
            "policy_version": "none",
            "sanitized_payload_digest": digest,
            "sanitizer_version": "none",
        },
        "policies": [policy_proof(name, graph)],
        "mutation": {"batch_id": name, "operations": operations, "outbox": []},
    }


def _requests(
    changed: Iterable[CatalogWrite], bound: int
) -> Iterator[list[CatalogWrite]]:
    """The groups of a write; doubtful connectors come last and each on its own."""
    shared: list[CatalogWrite] = []
    alone: list[CatalogWrite] = []
    for write in changed:
        (alone if _serves_unknown_class(write) else shared).append(write)
    yield from _fitting(shared, bound)
    for write in alone:
        yield [write]


def _serves_unknown_class(write: CatalogWrite) -> bool:
    """Whether a served class is neither the engine's nor typed by this catalog.

    The engine probably refuses it, and it would take a whole group along.
    """
    typed = {s for s, p, o in write.triples if p == RDF_TYPE and o == OWL_CLASS}
    return any(
        p == f"{CP}servesClass"
        and o not in typed
        and not str(o).startswith((KG, CAT, CP))
        for _s, p, o in write.triples
    )


def _fitting(
    changed: Iterable[CatalogWrite], bound: int
) -> Iterator[list[CatalogWrite]]:
    """Groups of whole connectors within the bound; a larger one stands alone."""
    group: list[CatalogWrite] = []
    size = 0
    for write in changed:
        own = len(write.triples) + len(write.receipts) + _RECEIPT_TRIPLES
        if group and size + own > bound:
            yield group
            group, size = [], 0
        group.append(write)
        size += own
    if group:
        yield group


@dataclass(slots=True)
class _Store:
    """Sends groups of catalogs and takes out what the engine refuses."""

    client: Any
    graph: str
    known: _Known
    #: What a write of a connector takes out, by connector.
    outdated: Mapping[str, list[Triple]] = field(default_factory=dict)
    failed: dict[str, Exception] = field(default_factory=dict)
    #: Whether every request was answered.
    certain: bool = True

    async def write(self, group: Sequence[CatalogWrite]) -> None:
        """Write a group; the connectors that a refusal names are left out."""
        from medulla import EngineResponseError

        if not group:
            return
        try:
            await self._send(group)
        except EngineResponseError as refusal:
            if refusal.code == _LOST:  # nothing is written, and no content is at fault
                self._fail(group, refusal)
                return
            await self._without_faulty(group, refusal)
        except Exception as fault:  # not about the content: the next pass writes it
            logger.warning("%d catalogs are not written", len(group), exc_info=True)
            self.certain = False
            self._fail(group, fault)

    async def _without_faulty(
        self, group: Sequence[CatalogWrite], refusal: Exception
    ) -> None:
        named = [write for write in group if _names(str(refusal), write)]
        if named or len(group) == 1:
            faulty = named or group
            self._fail(faulty, refusal)
            await self.write([write for write in group if write not in faulty])
            return
        await self._search(group, refusal)

    async def _search(self, group: Sequence[CatalogWrite], refusal: Exception) -> None:
        """The refusal names no connector: try whom it points at, else halves."""
        suspects = _suspects(str(refusal), self.graph, group)
        if suspects and len(suspects) < len(group):
            await self._try_suspects(suspects, group, refusal)
        else:
            await self._by_halves(group, refusal)

    async def _try_suspects(
        self,
        suspects: Sequence[CatalogWrite],
        group: Sequence[CatalogWrite],
        refusal: Exception,
    ) -> None:
        """Send the suspects alone: only a refusal of its own fails a connector.

        When they get through, the guess was wrong and halves search the others.
        """
        rest = [write for write in group if write not in suspects]
        stopped = len(self.failed)
        await self.write(suspects)
        if len(self.failed) == stopped and len(rest) > 1:
            await self._by_halves(rest, refusal)
        else:
            await self.write(rest)

    async def _by_halves(
        self, group: Sequence[CatalogWrite], refusal: Exception
    ) -> None:
        """The engine named nobody: halves find the faulty one with few requests."""
        half, stopped = len(group) // 2, len(self.failed)
        await self.write(group[:half])
        rest = group[half:]
        if len(rest) > 1 and len(self.failed) == stopped:
            # The first half is through, so the fault is in this one: no use sending it.
            await self._by_halves(rest, refusal)
        else:
            await self.write(rest)

    def _fail(self, writes: Iterable[CatalogWrite], cause: Exception) -> None:
        for write in writes:
            logger.warning(
                "the catalog of %s is not written: %s", write.connector, cause
            )
            self.failed[write.connector] = cause

    async def _send(self, group: Sequence[CatalogWrite]) -> None:
        """One commit for the group, in steps of at most the batch bound each."""
        known = _Known(self.known.tenant, self.known.position, dict(self.known.state))
        triples: list[Triple] = []
        changes: list[Triple] = []
        for write in group:
            triples += [*write.receipts, *write.triples]
            changes += known.advance(write).triples()
        parts = _chunks([*triples, *changes], batch_max_triples())
        bodies = [to_ntriples(part) for part in parts]
        removed = [t for w in group for t in self.outdated.get(w.connector, ())]
        envelope = _envelope(self.graph, removed, bodies)
        await _commit_again(self.client, self.graph, envelope)
        self.known = known


#: The code of a commit that lost to another writer; the engine has then written nothing.
_LOST = "WRITE_CONFLICT"


async def _commit_again(client: Any, graph: str, envelope: dict[str, Any]) -> None:
    """Commit the envelope; one that lost to another writer is sent again at once.

    The engine compares only the version of the graph, so exactly this request fits as
    soon as the other writer is through (ARBORA-FLEET-R041.17.8).
    """
    from medulla import EngineResponseError

    terms = ImportTerms()
    while True:
        try:
            return await _commit(client, graph, envelope)
        except EngineResponseError as refusal:
            pause = terms.next_pause() if refusal.code == _LOST else None
            if pause is None:
                raise
        await asyncio.sleep(pause)


async def _commit(client: Any, graph: str, envelope: dict[str, Any]) -> None:
    """Commit the envelope once: repeated after a lost answer it finds the first commit."""
    from medulla import EngineResponseError
    from medulla.generated.transactions import send_apply_change_envelope_draft

    try:
        answer = await send_apply_change_envelope_draft(
            client, {"draft": envelope}, graph, idempotency_key=envelope["envelope_id"]
        )
    except EngineResponseError as refusal:
        if refusal.code != "CONFLICT":  # the wire's word for another graph version
            raise
        raise EngineResponseError(_LOST, str(refusal)) from refusal
    payload = getattr(answer, "payload", answer)
    committed = payload.get("batch_id") if isinstance(payload, Mapping) else None
    if committed != envelope["mutation"]["batch_id"]:
        raise EngineResponseError(_LOST, "the catalog change is not committed")


#: What a refusal says of the fault when it names no node: the digest of a term, or the
#: place of a row among those that the engine made of the triples.
_DIGEST = re.compile(r"\bsha256 ([0-9a-f]{64})\b")
_ROW = re.compile(r"\boperation (\d+):")


def _suspects(
    refusal: str, graph: str, group: Sequence[CatalogWrite]
) -> list[CatalogWrite]:
    """The connectors that a refusal points at without naming them; a guess."""
    digests = set(_DIGEST.findall(refusal))
    if digests:
        return [write for write in group if not digests.isdisjoint(_digests(write))]
    row = _ROW.search(refusal)
    return _around(int(row[1]), graph, group) if row else []


def _digests(write: CatalogWrite) -> Iterator[str]:
    for term in {t for triple in write.triples for t in triple if isinstance(t, str)}:
        yield hashlib.sha256(f"<{term}>".encode()).hexdigest()


def _around(row: int, graph: str, group: Sequence[CatalogWrite]) -> list[CatalogWrite]:
    """Whose node is about at this row: the engine writes the nodes sorted by their name.

    What it holds already has no row, so the place is not exact. The nodes of one
    connector stand together, which makes the neighbours a good guess.
    """
    nodes = {f"__named_graph__:{graph}": ""}
    for write in group:
        for triple in (*write.receipts, *write.triples):
            nodes.setdefault(triple[0], write.connector)
    near = sorted(nodes)[max(row - 1, 0) : row + 2]
    owners = {nodes[node] for node in near}
    return [write for write in group if write.connector in owners]


def _names(refusal: str, write: CatalogWrite) -> bool:
    """Whether the refusal names a node of this connector."""
    text = refusal + " "
    node = connector_iri(write.connector)
    asset = f"urn:arbora:asset:{quote(write.connector, safe='')}:"
    # ``:crm`` must not match ``:crm-two``.
    return asset in text or any(f"{node}{end}" in text for end in " >;,.()[]\"'\n")


def _chunks(triples: list[Triple], size: int) -> Iterator[list[Triple]]:
    """Parts within the bound; one node stands whole in one part."""
    nodes: dict[str, list[Triple]] = {}
    for triple in triples:
        nodes.setdefault(triple[0], []).append(triple)
    part: list[Triple] = []
    for node in nodes.values():
        if part and len(part) + len(node) > size:
            yield part
            part = []
        part += node
    if part:
        yield part


def batch_max_triples() -> int:
    """The batch bound: the engine value ``catalog.onboard_batch_max_triples``."""

    return int(read_env("ARBORA_CATALOG_ONBOARD_BATCH_MAX_TRIPLES"))


def _term_from_row(term: Any) -> str | tuple[str]:
    value = str(term["value"] if isinstance(term, Mapping) else term)
    literal = isinstance(term, Mapping) and term.get("kind") == "literal"
    return (value,) if literal else value


async def _select(client: Any, graph: str, query: str) -> list[list[Any]]:
    from medulla.generated.reasoning import send_sparql

    result = await send_sparql(client, {"query": query}, graph)
    payload = getattr(result, "payload", result)
    rows = payload.get("rows", []) if isinstance(payload, Mapping) else []
    return [list(row) for row in rows]


def _stored_query(subjects: list[str]) -> str:
    """The triples of these items and of their attachments.

    ``BIND`` stands behind the pattern. In front of it ``?n`` is free, and the engine
    reads every triple of the graph for each call.
    """
    values = " ".join(f"<{s}>" for s in subjects)
    links = " UNION ".join(
        f"{{ ?n <{CAT}{link}> ?s . ?n ?p ?o }}" for link in ("assignedTo", "from", "to")
    )
    return (
        f"SELECT ?s ?n ?p ?o WHERE {{ VALUES ?s {{ {values} }} "
        f"{{ ?s ?p ?o BIND(?s AS ?n) }} UNION {links} }}"
    )


async def _stored(
    client: Any, graph: str, items: list[str]
) -> list[tuple[str, Triple]]:
    """Every stored triple of these items and of their attachments, each with its item."""
    out: list[tuple[str, Triple]] = []
    for start in range(0, len(items), _ITEMS_AT_ONCE):
        query = _stored_query(items[start : start + _ITEMS_AT_ONCE])
        for item, node, predicate, value in await _select(client, graph, query):
            triple = (_value_iri(node), _value_iri(predicate), _term_from_row(value))
            out.append((_value_iri(item), triple))
    return out


def _value_iri(term: Any) -> str:
    return str(term["value"] if isinstance(term, Mapping) else term)
