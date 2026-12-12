"""The offline ``arbora-inventory`` command (ARBORA-OPS-R959.8).

``build --replay`` runs from a snapshot file with no fleet client and no
socket. Live collection needs the served operation.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from arbora.inventory.build import build_records
from arbora.inventory.describe import facts_from_rows, render_machine_markdown
from arbora.inventory.records import (
    RecordEntity,
    RecordRelationship,
    RecordSet,
    canonical_text,
)
from arbora.inventory.refusal import InventoryRefused
from arbora.inventory.snapshot import InventoryBundle, verify_bundle
from arbora.pin_lag.medulla import PinLagUnavailable, require_machine_functions

__all__ = ["main"]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="arbora-inventory")
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build", help="build the canonical record set")
    build.add_argument("--hosts", required=True, type=Path)
    build.add_argument("--tenant", required=True)
    build.add_argument("--replay", type=Path)
    build.add_argument("--snapshot-out", type=Path)
    build.add_argument("--records-out", type=Path)
    describe = sub.add_parser("describe", help="render one machine as Markdown")
    describe.add_argument("--records", required=True, type=Path)
    describe.add_argument("--machine", required=True)
    return parser


def _refuse(refused: InventoryRefused) -> int:
    print(
        f"{refused.code} {json.dumps(refused.details, sort_keys=True)}", file=sys.stderr
    )
    return 1


def _build(args: argparse.Namespace) -> int:
    if args.replay is None:
        print("live collection needs the served operation", file=sys.stderr)
        return 2
    try:
        require_machine_functions()
    except PinLagUnavailable as missing:
        return _refuse(InventoryRefused("UNAVAILABLE", {"missing": missing.missing}))
    import medulla.engine as machine

    yaml = args.hosts.read_text(encoding="utf-8")
    try:
        digest = str(machine.machine_hosts_digest(yaml))
        bundle = InventoryBundle.model_validate_json(
            args.replay.read_text(encoding="utf-8")
        )
        verify_bundle(bundle, digest)
        records = build_records(args.tenant, yaml, bundle)
    except InventoryRefused as refused:
        return _refuse(refused)
    except ValueError as refused:
        return _refuse(InventoryRefused("HOSTS_FILE_INVALID", {"reason": str(refused)}))
    text = records.canonical_json()
    if args.snapshot_out is not None:
        args.snapshot_out.write_text(canonical_text(bundle.dump()), encoding="utf-8")
    if args.records_out is not None:
        args.records_out.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text + "\n")
    return 0


_RELATED_BACK = frozenset({"observes", "transitionOf"})


def _machine_entity(records: RecordSet, name: str) -> RecordEntity | None:
    """The Machine entity whose ``machineName`` is ``name``, if any."""
    return next(
        (
            e
            for e in records.entities
            if e.node_type == "Machine" and e.properties.get("machineName") == name
        ),
        None,
    )


def _related(
    machine_id: str, records: RecordSet
) -> tuple[set[str], list[RecordRelationship]]:
    """Every entity id related to the machine, and the edges that relate them."""
    related = {machine_id}
    edges: list[RecordRelationship] = []
    for rel in records.relationships:
        if rel.source == machine_id and rel.relationship.startswith("has"):
            related.add(rel.target)
            edges.append(rel)
        elif rel.target == machine_id and rel.relationship in _RELATED_BACK:
            related.add(rel.source)
            edges.append(rel)
    return related, edges


def _property_rows(
    entity_id: str, properties: dict[str, Any]
) -> list[tuple[str, str, Any]]:
    """One row per value of each property of one entity."""
    rows: list[tuple[str, str, Any]] = []
    for key, value in sorted(properties.items()):
        values = value if isinstance(value, list) else [value]
        rows.extend((entity_id, key, item) for item in values)
    return rows


def _rows(records: RecordSet, name: str) -> list[tuple[str, str, Any]]:
    """The ``?s ?p ?o`` rows of one machine: its estate, its parts and its edges.

    Every entity also carries one ``type`` row so the folder knows each
    subject's class; the machine's identity tier is a property of the record
    set itself.
    """
    machine = _machine_entity(records, name)
    if machine is None:
        raise InventoryRefused("MACHINE_NOT_FOUND", {})
    by_id = {e.id: e for e in records.entities}
    related, _ = _related(machine.id, records)
    rows: list[tuple[str, str, Any]] = []
    for entity_id in sorted(related):
        entity = by_id[entity_id]
        rows.append((entity_id, "type", entity.node_type))
        rows.extend(_property_rows(entity_id, entity.properties))
    # The edges inside the estate: the ownership edges, the observation and
    # transition edges, and the bond membership edges between the parts.
    rows.extend(
        (r.source, r.relationship, r.target)
        for r in records.relationships
        if r.source in related and r.target in related
    )
    return rows


def _describe(args: argparse.Namespace) -> int:
    try:
        data = json.loads(args.records.read_text(encoding="utf-8"))
        records = RecordSet.from_object(data)
        facts = facts_from_rows(_rows(records, args.machine))
    except InventoryRefused as refused:
        return _refuse(refused)
    except (ValueError, KeyError):
        return _refuse(InventoryRefused("MACHINE_NOT_FOUND", {}))
    sys.stdout.write(render_machine_markdown(facts))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
    except SystemExit as usage:
        return int(usage.code) if isinstance(usage.code, int) else 2
    return _build(args) if args.command == "build" else _describe(args)
