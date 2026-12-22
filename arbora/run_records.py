"""The records of a run: arbora's process writes them, the run's owner reads them.

A record (``RunEvent``) names the person of the run, and the engine keeps it for arbora's
process alone (ARBORA-OPS-R021.4.5.1.2.1). So nobody can write a record that arbora
believes, and a person needs no general right to write in order to have a history.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

__all__ = ["RUN_RECORD_KINDS", "Query", "read_run_records", "write_run_record"]

#: Every kind of event of a run that is kept. The process writes no other.
RUN_RECORD_KINDS = frozenset(
    {
        # What the harness reports of the run and of its tasks.
        "run_started",
        "node_transition",
        "graph_complete",
        "error",
        "run_cancelled",
        "task_started",
        "task_completed",
        "task_failed",
        "task_cancelled",
        "task_blocked",
        "task_skipped",
        "spawned_child",
        "public_summary",
        "media_attached",
        "media_dropped",
        "media_fallback",
        "render_receipt_checked",
        "program_reuse",
        "step_usage",
        # What arbora reports: an intent tool that the run called.
        "tool_call",
    }
)

Query = Callable[[str, Mapping[str, Any]], Any]


def write_run_record(engine: Any, node_id: str, properties: dict[str, Any]) -> bool:
    """Create one record; ``False`` when no engine is there to take it.

    The served engine writes it as arbora's process. A record's id is unique, so it is a
    create: the served engine refuses ``AddNode`` on a graph whose write path is cold.
    """
    served = getattr(engine, "create_run_record", None)
    create = served or getattr(engine, "create_node", None)
    if callable(create):
        create(node_id, "RunEvent", properties)
        return True
    batch = getattr(engine, "batch_typed_mutations", None)
    if callable(batch):
        node = {"kind": "node", "id": node_id, "node_type": "RunEvent"}
        batch([{**node, "properties": properties}])
        return True
    add = getattr(engine, "add_node", None)
    if callable(add):
        add(node_id, "RunEvent", properties)
        return True
    return False


def read_run_records(
    engine: Any, item: Mapping[str, Any], query: str, params: Mapping[str, Any]
) -> tuple[Any, Query]:
    """The records of the run of ``item``, and the reader that found them.

    ``item`` is the run's work item, already found to be the caller's own. An older
    version wrote the records in the caller's name. They are shown as history, and only
    for an item of that time: the engine names the submitter of every newer item, so a
    record that a person writes about a newer run is never read.
    """
    own: Query = engine.query_cypher
    process: Query = getattr(engine, "query_run_records", own)
    rows = process(query, params)
    if rows == [] and item.get("submitter") is None:
        return own(query, params), own
    return rows, process
