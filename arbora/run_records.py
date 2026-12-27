"""The records of a run: arbora's process writes them, the run's owner reads them.

A record (``RunEvent``) names the person of the run and belongs to arbora's process
(ARBORA-OPS-R021.4.5.1.2.1). The engine lets nobody else create a row in the name of that
owner, or see and change a private row of it. So a person needs no general right to write
in order to have a history.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from functools import partial
from typing import Any

from arbora.core.in_order import InOrder

__all__ = [
    "RUN_RECORDS",
    "RUN_EVENT_KINDS",
    "RUN_RECORD_KINDS",
    "Query",
    "read_run_records",
    "run_record_query",
    "write_run_record",
]

#: The records under way, in the order of their run. A run asks its model again, and ends,
#: only after what it did is written (ARBORA-A2A-R001.10).
RUN_RECORDS = InOrder()
#: What the harness reports of a run and of its tasks. It gives each one a number.
RUN_EVENT_KINDS = frozenset(
    {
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
        # What a run knew before its first request, what it remembered at its end, and
        # what it went without.
        "run_opened",
        "run_remembered",
        "alternative_taken",
        "shortcut_taken",
        "part_refused",
        "record_not_kept",
        # A run or a step of it is put aside until its person decided.
        "run_parked",
        "task_parked",
    }
)
#: Every kind of event of a run that is kept. The process writes no other.
RUN_RECORD_KINDS = RUN_EVENT_KINDS | frozenset(
    {
        # What arbora reports: an intent tool that the run called, and that a person's
        # pause holds the run or holds it no more (ARBORA-CAPACITY-R756.3).
        "tool_call",
        "run_paused",
        "run_resumed",
        # A change or a command in the folder of a person (ARBORA-ACP-R001.11.8).
        "client_effect",
    }
)

#: Reads the records of one run: a condition, what to return, and the parameters.
Query = Callable[[str, str, Mapping[str, Any]], Any]

#: Only a record that arbora's process wrote, and only for this person.
_OF_THE_PERSON = (
    "AND e._owner_id = $writer AND e.principal = $principal AND e.tenant = $tenant "
)


def run_record_query(where: str, returning: str, *, kept_by_process: bool) -> str:
    """The query for the records of the run ``$run_id``. No other code writes one.

    The engine looks up the first equality in its index, so the run stands first: the type
    would give the records of every run.
    """
    whose = _OF_THE_PERSON if kept_by_process else ""
    return (
        f"MATCH (e) WHERE e.run_id = $run_id AND e.type = 'RunEvent' {whose}"
        f"AND {where} RETURN {returning}"
    )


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
    engine: Any,
    item: Mapping[str, Any],
    where: str,
    returning: str,
    params: Mapping[str, Any],
) -> tuple[Any, Query]:
    """The records of the run of ``item``, and the reader that found them.

    ``item`` is the run's work item, already found to be the caller's own. An older
    version wrote the records in the caller's name. They are shown as history, and only
    for an item of that time: the engine names the submitter of every newer item, so a
    record that a person writes about a newer run is never read.
    """
    person = item.get("submitter")
    own = _own_records(engine)
    process = _kept_records(engine, person, own)
    rows = process(where, returning, params)
    if rows == [] and person is None:
        return own(where, returning, params), own
    return rows, process


def _kept_records(engine: Any, person: Any, own: Query) -> Query:
    """The records that arbora's process kept; ``own`` for an engine without a process."""
    kept = getattr(engine, "query_run_records", None)
    return own if kept is None else partial(kept, submitter=person)


def _own_records(engine: Any) -> Query:
    """The records that the caller may read in their own name."""

    def own(where: str, returning: str, params: Mapping[str, Any]) -> Any:
        query = run_record_query(where, returning, kept_by_process=False)
        return engine.query_cypher(query, params)

    return own
