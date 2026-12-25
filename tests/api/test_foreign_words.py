"""A word that this version does not know never hides a list (ARBORA-OPS-R905)."""

from __future__ import annotations

import logging
import typing
from collections.abc import Iterator
from enum import Enum
from types import SimpleNamespace
from typing import Any, Literal

import pytest
from pydantic import BaseModel

from arbora.api.domain.finance.read_models import Freshness, OrderItem
from arbora.api.domain.ingest.service import (
    DriftRecord,
    IngestJobRecord,
    IngestSyncReceipt,
    QuarantineRecord,
    job_value,
)
from arbora.api.ops import agents, tenant_graphs
from arbora.api.ops.development import ProposalEntry
from arbora.api.ops.ecosystem import IncidentRow
from arbora.api.ops.evolution import ProposalItem, ScheduleItem
from arbora.api.ops.finance_receipts import LedgerEntry, ReceiptItem
from arbora.api.ops.ingest import IngestJobRecordValue, IngestSyncResult
from arbora.api.ops.registry_factory import get_registry
from arbora.api.ops.sessions import DiscoveryProgress
from arbora.api.ops.usage import TurnTiming
from arbora.core.foreign_words import UNKNOWN, ForeignWords, _note
from arbora.core.work_item_status import WorkItemStatus
from arbora.ingest.connector_sources import _JOB_STATUS, ConnectorIngestRunner
from arbora.security.elevation import ElevationView

pytestmark = pytest.mark.spec("ARBORA-OPS-R905")

#: Every row whose words another system chooses.
FOREIGN: tuple[type[ForeignWords], ...] = (
    DiscoveryProgress,
    DriftRecord,
    ElevationView,
    Freshness,
    IncidentRow,
    IngestJobRecord,
    IngestJobRecordValue,
    IngestSyncReceipt,
    LedgerEntry,
    OrderItem,
    ProposalEntry,
    ProposalItem,
    QuarantineRecord,
    ReceiptItem,
    ScheduleItem,
    TurnTiming,
    agents.TaskRecord,
    tenant_graphs.TenantGraph,
)
#: The served lists whose state arbora computes itself, so no word there can be new.
OWN = frozenset(
    {
        "ApprovalItem",
        "DesignAgent",
        "ExecutionChildRun",
        "ExecutionStep",
        "PolicyEntity",
        "ReplicaGeneration",
        "RunCall",
        "RunningAgent",
    }
)
STATE_NAMES = frozenset(
    {"state", "status", "phase", "outcome", "verdict", "availability", "lifecycle"}
)


class Row(ForeignWords):
    state: Literal["open", "closed", "unknown"]
    note: str = ""


@pytest.fixture(autouse=True)
def fresh_notes() -> Iterator[None]:
    _note.cache_clear()
    yield
    _note.cache_clear()


def test_a_new_word_is_shown_and_named_once_in_the_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, "arbora.core.foreign_words"):
        rows = [Row.model_validate({"state": "held"}) for _ in range(3)]
    dumped = rows[0].model_dump(mode="json")
    assert dumped == {"state": UNKNOWN, "note": "", "unknown_words": {"state": "held"}}
    assert Row.model_validate(dumped) == rows[0]  # the pipeline checks it once more
    assert [r.getMessage() for r in caplog.records] == [
        "Row.state has a word that this version does not know: held"
    ]


def test_a_known_word_keeps_the_old_answer() -> None:
    assert Row(state="open").model_dump(mode="json") == {"state": "open", "note": ""}


@pytest.mark.parametrize("word", ["two words", "x" * 41, "<b>", "", "a@b.example"])
def test_a_text_that_is_no_short_code_is_left_out(
    word: str, caplog: pytest.LogCaptureFixture
) -> None:
    row = Row.model_validate({"state": word})
    assert row.state == UNKNOWN and row.unknown_words == {}
    assert not word or word not in caplog.text


@pytest.mark.parametrize("bad", [None, 3, ["open"], {"open": 1}])
def test_a_malformed_field_is_still_refused(bad: Any) -> None:
    with pytest.raises(ValueError):
        Row.model_validate({"state": bad})


@pytest.mark.parametrize("model", FOREIGN, ids=lambda model: model.__name__)
def test_each_foreign_field_takes_a_new_word(model: type[ForeignWords]) -> None:
    for name in model.foreign:
        key = model.model_fields[name].alias or name
        shown = _shown(model, {key: "brand_new"})
        assert shown[key] == UNKNOWN and shown["unknown_words"] == {key: "brand_new"}
        assert _closed(model.model_fields[name].annotation) >= {UNKNOWN}


def test_a_payment_of_an_unknown_state_needs_no_refusal_code() -> None:
    entry = LedgerEntry.model_validate(
        {
            "entry_id": "e1",
            "direction": "debit",
            "amount": "1.00",
            "currency": "EUR",
            "status": "reversed",
            "refusal_code": None,
            "at_ms": 1,
        }
    )
    assert entry.status == UNKNOWN and entry.direction == "debit"


def test_an_elevation_of_an_unknown_state_has_no_time_left() -> None:
    lease = {
        "elevation_id": "l1",
        "grantee": "p",
        "status": "suspended",
        "scopes": [],
        "span_ms": 1,
        "justification": "j",
        "request_digest": "d",
        "requested_at_ms": 1,
        "revision": 1,
        "hard_expires_at_ms": 9_000,
    }
    view = ElevationView.from_lease(lease, 1_000)
    assert view.status == UNKNOWN and view.remaining_ms == 0


@pytest.mark.parametrize("word", ["auth-required", "brand_new"])
def test_a_task_of_an_unknown_state_is_shown(word: str) -> None:
    body = {"id": "t1", "status": {"state": word}, "metadata": {}}
    record = agents.task_record(SimpleNamespace(model_dump=lambda **_: body))
    assert record["state"] == UNKNOWN and record["error_code"] is None
    assert record["unknown_words"] == {"state": word}


def test_a_graph_in_an_unknown_phase_is_not_shown_as_being_made() -> None:
    graph = tenant_graphs._graph({"name": "g1", "materialization": "rehydrating"})
    assert graph.lifecycle == UNKNOWN and graph.provisioning is None


def test_every_status_of_a_job_is_mapped_and_a_new_one_is_unknown() -> None:
    assert set(_JOB_STATUS) == {status.value for status in WorkItemStatus}
    record = ConnectorIngestRunner._job_record(
        "t", "j1", {"status": "parked", "updated_at_ms": 5}
    )
    value = IngestJobRecordValue.model_validate(job_value(record))
    assert value.state == UNKNOWN and value.finished_at_ms is None
    assert value.unknown_words == {"state": "parked"}


@pytest.mark.parametrize(
    ("word", "status"),
    [("dead_letter", "failed"), ("cancelled", "failed"), ("parked", UNKNOWN)],
)
def test_the_same_key_again_never_calls_a_dead_job_queued(
    word: str, status: str
) -> None:
    receipt = ConnectorIngestRunner._receipt("j1", "s1", "t", "full", word)
    assert receipt.status == status
    served = receipt.model_dump(mode="json", exclude_none=True)
    IngestSyncResult.model_validate({"value": served})


def _shown(model: type[ForeignWords], row: dict[str, Any]) -> dict[str, Any]:
    """The row as the model takes it, before its other fields are checked."""
    rule: Any = model._keep_the_row
    return rule(row)


def _closed(annotation: Any) -> set[str]:
    """The words of a closed text type; empty for any other type."""
    if isinstance(annotation, type) and issubclass(annotation, Enum):
        return {str(member.value) for member in annotation}
    args = typing.get_args(annotation)
    if typing.get_origin(annotation) is Literal:
        return {word for word in args if isinstance(word, str)}
    return set().union(*map(_closed, args)) if args else set()


def _rows(annotation: Any, listed: bool, seen: set[Any]) -> Iterator[type[BaseModel]]:
    """Every model that stands in a list below this type."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        if (annotation, listed) in seen:
            return
        seen.add((annotation, listed))
        if listed:
            yield annotation
        for field in annotation.model_fields.values():
            yield from _rows(field.annotation, listed, seen)
        return
    inner = listed or typing.get_origin(annotation) in (list, tuple, dict)
    for part in typing.get_args(annotation):
        yield from _rows(part, inner, seen)


def test_every_served_list_with_a_closed_state_says_whose_words_it_holds() -> None:
    found: dict[str, bool] = {}
    for op in get_registry():
        for row in _rows(op.result, False, set()):
            named = row.model_fields.keys() & STATE_NAMES
            if any(_closed(row.model_fields[name].annotation) for name in named):
                found[row.__name__] = issubclass(row, ForeignWords)
    own = {name for name, foreign in found.items() if not foreign}
    assert own == OWN, "a new list: use ForeignWords, or add it when arbora computes it"
