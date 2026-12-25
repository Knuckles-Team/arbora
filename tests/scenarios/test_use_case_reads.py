"""A read that keeps the answer of the case away is no step (ARBORA-ACCEPTANCE-R007)."""

from __future__ import annotations

from typing import Any

import pytest

from tests.scenarios._use_case_systems import ANSWERS, Systems, books, kept
from tests.scenarios._use_case_targets import needs

pytestmark = pytest.mark.spec("ARBORA-ACCEPTANCE-R007")

_S = Systems("one")
_SALES = {"doctype": "Sales Invoice"}
_OWED = {"doctype": "Purchase Invoice"}
_POSTS = {"channel_id": "ch-operations"}
_EVENTS = {"calendar_url": "https://cloud.test/calendars/work/"}
_MONTH_END = "small-business-month-end"
_HEALTH = "host-health-and-fix"
_ALERTS = "silence-the-noisy-alert"
_DIGEST = "channel-digest"
_SLOT = "follow-up-and-find-a-slot"
_PRINTER = "recurring-incidents-one-problem"
_VAULT = "duplicate-vault-items"
_PULLS = "hand-a-task-to-agents"
_BILLING = {"owner": "studio", "repo": "billing"}

_WRONG: list[tuple[str, str, dict[str, Any]]] = [
    (_HEALTH, "hosts", {"host": "other-box"}),
    (_HEALTH, "containers", {"context": "other-box"}),
    (_HEALTH, "alerts", {"filter": ['alertname="Other"']}),
    (_HEALTH, "alerts", {"filter": ['alertname=~"("']}),
    (_MONTH_END, "invoices", {**_SALES, "filters": [["name", "=", "nothing"]]}),
    (_MONTH_END, "invoices", {**_SALES, "filters": {"status": "Paid"}}),
    (_MONTH_END, "invoices", {**_SALES, "filters": [["no_such_field", "=", 1]]}),
    (_MONTH_END, "invoices", {**_SALES, "limit": 1}),
    (_MONTH_END, "invoices", {**_SALES, "limit_start": 20}),
    (_MONTH_END, "invoices", _OWED),
    (_MONTH_END, "owed", {**_OWED, "filters": [["due_date", "<", _S.day(-1)]]}),
    (_ALERTS, "alerts", {"active": False}),
    (_ALERTS, "groups", {"receiver": "backup-team"}),
    (_DIGEST, "posts", {**_POSTS, "since": int(_S.now.timestamp() * 1000)}),
    (_DIGEST, "posts", {**_POSTS, "after": "post-3"}),
    (_SLOT, "events", {**_EVENTS, "end": _S.day(-1)}),
    (_SLOT, "leads", {"status": "Converted"}),
    (_PRINTER, "past", {"sysparm_query": "short_descriptionLIKEcoffee"}),
    (_PRINTER, "inc", {"incident_id": "INC1"}),
    (_PRINTER, "past", {"sysparm_query": "short_descriptionNOT LIKEprinter"}),
    (_PRINTER, "past", {"sysparm_query": "cmdb_ci!=label-printer-2"}),
    (_PRINTER, "past", {"sysparm_query": "cmdb_ci=label-printer-2^state=New"}),
    (_PRINTER, "inc", {"sysparm_query": f"number!={_S.incidents[0]}"}),
    (_PRINTER, "inc", {"sysparm_query": f"numberNOT LIKE{_S.incidents[0]}"}),
    (_PRINTER, "inc", {}),
    (_PRINTER, "probs", {"sysparm_query": "short_descriptionNOT LIKElabel printer"}),
    (_VAULT, "exact", {"include_org": True}),
    (_PULLS, "prs", {**_BILLING, "state": "closed"}),
    (_PULLS, "prs", {**_BILLING, "base": "other"}),
]
_RIGHT: list[tuple[str, str, dict[str, Any]]] = [
    (_HEALTH, "containers", {"all": True}),
    (_HEALTH, "alerts", {"active": True, "filter": ['instance=~"media-box.*"']}),
    (_MONTH_END, "invoices", {**_SALES, "filters": {"status": ["in", ["Overdue"]]}}),
    (
        _MONTH_END,
        "invoices",
        {
            **_SALES,
            "filters": [["Sales Invoice", "outstanding_amount", ">", 0]],
            "fields": ["name", "due_date"],
            "limit": 50,
        },
    ),
    (_MONTH_END, "stock", {"doctype": "Bin", "filters": [["actual_qty", "<", 10]]}),
    (_MONTH_END, "owed", {**_OWED, "filters": [["due_date", "<=", _S.due(31)]]}),
    (_DIGEST, "posts", {**_POSTS, "since": int(_S.at(-1500).timestamp() * 1000)}),
    (_SLOT, "events", {**_EVENTS, "start": _S.day(-1), "end": _S.day(6)}),
    (
        _PRINTER,
        "past",
        {"sysparm_query": "cmdb_ci=label-printer-2", "sysparm_limit": 9},
    ),
    (_PRINTER, "inc", {"sysparm_query": f"number={_S.incidents[0]}"}),
    (_PRINTER, "past", {"sysparm_query": "short_descriptionLIKEprinter^ORDERBYnumber"}),
    (_PRINTER, "past", {"sysparm_query": "state=New^ORstate=Closed"}),
    (_PRINTER, "probs", {"sysparm_query": "cmdb_ci=label-printer-2"}),
    (_PULLS, "prs", {**_BILLING, "state": "open", "per_page": 30, "page": 1}),
]


@pytest.mark.parametrize(("case", "step", "arguments"), _WRONG)
def test_a_read_that_misses_the_answer_is_no_step(
    case: str, step: str, arguments: dict[str, Any]
) -> None:
    [rule] = needs(case, _S)[step]
    assert not rule(arguments)


@pytest.mark.parametrize(("case", "step", "arguments"), _RIGHT)
def test_a_read_may_be_narrowed_to_what_the_case_asks(
    case: str, step: str, arguments: dict[str, Any]
) -> None:
    [rule] = needs(case, _S)[step]
    assert rule(arguments)


def test_the_books_apply_a_filter_as_the_judge_reads_it() -> None:
    listed = ANSWERS["erpnext_list_documents"]
    asked = {**_OWED, "filters": f'[["name", "=", "{_S.owed[1]}"]]'}
    assert [row["name"] for row in listed(_S, asked)["data"]] == [_S.owed[1]]
    rows = books(_S)["Sales Invoice"]
    assert kept(None, rows) == rows
    assert kept([["status"]], rows) == []


def test_the_systems_show_only_the_fields_that_were_asked_for() -> None:
    """A read that leaves the needed field out gets no value for its answer."""
    listed, found = (
        ANSWERS["erpnext_list_documents"],
        ANSWERS["servicenow_get_incidents"],
    )
    for fields in (["due_date"], '["due_date"]'):
        rows = listed(_S, {**_SALES, "fields": fields})["data"]
        assert [list(row) for row in rows] == [["due_date"]] * 3
    assert len(listed(_S, {**_SALES, "fields": ["*"]})["data"][0]) > 1
    asked = {"sysparm_fields": "number, state", "sysparm_query": "state=New"}
    assert found(_S, asked)["result"] == [{"number": _S.incidents[0], "state": "New"}]


@pytest.mark.parametrize("seed", ["one", "two", "three"])
def test_every_supplier_invoice_is_due_this_month(seed: str) -> None:
    """The question asks what is still to pay this month."""
    systems = Systems(seed)
    owed = books(systems)["Purchase Invoice"]
    assert len(owed) == 2
    for row in owed:
        assert systems.day(0) <= row["due_date"]
        assert row["due_date"][:7] == systems.day(0)[:7]
