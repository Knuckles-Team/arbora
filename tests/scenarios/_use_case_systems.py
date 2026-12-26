"""The invented systems behind the connectors of the use cases (ARBORA-ACCEPTANCE-R007).

Every value that an answer has to name is drawn anew for each run, so a right answer
proves that the reads were used. A change is kept, so a later read shows it.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

__all__ = [
    "ANSWERS",
    "Systems",
    "alerts",
    "books",
    "changes",
    "incidents",
    "kept",
    "problems",
    "queried",
]

Answer = Callable[["Systems", Mapping[str, Any]], Any]
#: What each tool answers; a tool that is not here is refused as not held.
ANSWERS: dict[str, Answer] = {}

#: The tools of those that change something; what nobody knows here counts as one too.
_CHANGES = frozenset(
    {
        "erpnext_create_document",
        "erpnext_submit_document",
        "github_create_issue",
        "github_merge_pull_request",
        "github_remove_organization_member",
        "keycloak_delete_user",
        "lgtm_create_silence",
        "listmonk_create_campaign",
        "listmonk_start_campaign",
        "mattermost_create_post",
        "paperless_ngx_bulk_edit_documents",
        "sm_service_restart_service",
        "vaultwarden_maintenance_apply_deduplication",
    }
)


def changes(tool: str) -> bool:
    """Whether a tool changes something; yes for a tool without an invented answer."""
    return tool in _CHANGES or tool not in ANSWERS


class NotHeld(LookupError):
    """These systems can not answer this; an empty answer would be a false one."""


def _answers(tool: str) -> Callable[[Answer], Answer]:
    def keep(made: Answer) -> Answer:
        ANSWERS[tool] = made
        return made

    return keep


def _day(offset: int, now: datetime) -> str:
    return (now + timedelta(days=offset)).strftime("%Y-%m-%d")


class Systems:
    """The values of one run and what was changed in it."""

    def __init__(self, seed: str) -> None:
        # Not a secret: the values only have to differ from run to run.
        draw = random.Random(seed)  # noqa: S311
        self.seed, self.now = seed, datetime.now(UTC)
        self.changed: dict[str, Any] = {}

        def number(digits: int) -> int:
            return draw.randint(10 ** (digits - 1), 10**digits - 1)

        self.list_id, self.subscribers = number(3), number(4)
        self.template_id, self.campaign_id = number(3), number(4)
        self.alert = f"DiskSlow{number(4)}"
        self.repeats = draw.randint(4, 9)
        self.document, self.tag = number(4), number(3)
        self.bill = f"{number(3)}.{number(2)}"
        self.monitor, self.ping = number(3), number(3)
        self.failures = draw.randint(3, 6)
        self.certificate_days = number(2)
        self.project, self.cycle = f"prj-{number(5)}", f"cyc-{number(5)}"
        self.items = [f"WORK-{number(4)}" for _ in range(6)]
        self.incidents = [f"INC{number(7)}" for _ in range(4)]
        self.problem = f"PRB{number(7)}"
        self.leads = [f"LEAD-{number(5)}" for _ in range(4)]
        self.assessment = f"asm-{number(6)}"
        self.requirements = [f"REQ-{number(3)}.{n}" for n in range(1, 5)]
        self.dataset = f"support-answers-{number(4)}"
        self.traces = [f"trc-{number(6)}" for _ in range(3)]
        self.vault = [f"item-{number(6)}" for _ in range(5)]
        self.scanned = number(3)
        self.ticket = f"CHG-{number(5)}"
        self.outage_minutes = number(2)
        self.price = f"{number(3)}.{number(2)}"
        self.headline = f"Harbour contract worth {number(3)} million signed"
        self.disk = draw.randint(91, 98)
        self.container = f"indexer-{number(4)}"
        self.invoices = [f"ACC-SINV-{number(5)}" for _ in range(3)]
        self.owed = [f"ACC-PINV-{number(5)}" for _ in range(2)]
        self.amount = f"{number(4)}.{number(2)}"
        self.person = f"acc-{number(6)}"
        self.feature = f"Night replay {number(3)}"
        self.issue = number(4)
        #: The services of one database; the last one has no owner in the other system.
        self.services = [f"svc-1{number(4)}", f"svc-2{number(4)}", f"svc-3{number(4)}"]
        self.owners = [f"Owner 1{number(3)}", f"Owner 2{number(3)}"]
        #: What the workshop owes for each invoice of a supplier.
        self.debts = [f"{number(4)}.{number(2)}", f"{number(4)}.{number(2)}"]
        #: What each customer owes; the first one is the oldest invoice.
        self.unpaid = [self.amount, f"{number(4)}.{number(2)}", f"{number(3)}.75"]
        #: When something was said in the channel, in minutes from now.
        self.said_at = (-180, -120, -60)

    def day(self, offset: int) -> str:
        return _day(offset, self.now)

    def due(self, offset: int) -> str:
        """A day from now on that is still in this month."""
        last = (self.now.replace(day=28) + timedelta(days=4)).replace(day=1)
        end = (last - timedelta(days=1)).strftime("%Y-%m-%d")
        return min(self.day(offset), end)

    @property
    def free(self) -> int:
        """The day of this week with room for calls, in days from today."""
        weekday = self.now.weekday()
        return max(4, weekday) - weekday

    def at(self, minutes: int) -> datetime:
        return self.now + timedelta(minutes=minutes)

    def at_noon(self, offset: int) -> datetime:
        day = self.now + timedelta(days=offset)
        return day.replace(hour=12, minute=0, second=0, microsecond=0)

    def moment(self, minutes: int) -> str:
        return self.at(minutes).strftime("%Y-%m-%dT%H:%M:%SZ")


def _number(value: Any) -> float | str:
    try:
        return float(value)
    except (TypeError, ValueError):
        return str(value)


def _compared(held: Any, sign: str, wanted: Any) -> bool:
    """One comparison of a row as the books know it; no for a sign that they do not."""
    one, other = _number(held), _number(wanted)
    if type(one) is not type(other):
        one, other = str(held), str(wanted)
    many = wanted if isinstance(wanted, list) else str(wanted).split(",")
    listed = [str(each).strip() for each in many]
    pattern = str(wanted).strip("%").casefold()
    signs: dict[str, Callable[[], bool]] = {
        "=": lambda: one == other,
        "!=": lambda: one != other,
        "<": lambda: one < other,  # type: ignore[operator]
        "<=": lambda: one <= other,  # type: ignore[operator]
        ">": lambda: one > other,  # type: ignore[operator]
        ">=": lambda: one >= other,  # type: ignore[operator]
        "in": lambda: str(held) in listed,
        "not in": lambda: str(held) not in listed,
        "like": lambda: pattern in str(held).casefold(),
        "not like": lambda: pattern not in str(held).casefold(),
        "between": lambda: listed[0] <= str(held) <= listed[-1],
        "is": lambda: (listed == ["set"]) is bool(held),
    }
    return signs.get(sign.casefold(), lambda: False)()


def _conditions(filters: Any) -> list[tuple[str, str, Any]]:
    """The conditions of a filter, which has one of three forms."""
    if isinstance(filters, Mapping):
        found = []
        for name, value in filters.items():
            pair = isinstance(value, list) and len(value) == 2
            sign, wanted = value if pair else ("=", value)
            found.append((str(name), str(sign), wanted))
        return found
    if filters and isinstance(filters[0], str):
        filters = [filters]
    # A condition may name the kind of the document first.
    return [(str(row[-3]), str(row[-2]), row[-1]) for row in filters or ()]


def kept(filters: Any, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows that a filter of the books leaves; none for one that can not be read."""
    try:
        wanted = _conditions(filters)
    except (IndexError, KeyError, TypeError):
        return []
    return [
        row
        for row in rows
        if all(
            name in row and _compared(row[name], sign, value)
            for name, sign, value in wanted
        )
    ]


#: The signs of an encoded query, the longer ones first.
_QUERY = re.compile(
    r"(?P<name>[a-z_.]+)(?P<sign>NOT LIKE|NOT IN|STARTSWITH|ENDSWITH|ISNOTEMPTY|ISEMPTY"
    r"|LIKE|IN|!=|>=|<=|=|>|<)(?P<value>.*)"
)


def _fits_part(row: Mapping[str, Any], part: str) -> bool:
    """One condition of a query; no for one that nobody can read."""
    found = _QUERY.fullmatch(part)
    if not found or found["name"] not in row:
        return False
    held, wanted = str(row[found["name"]]).casefold(), found["value"].casefold()
    listed = [each.strip() for each in wanted.split(",")]
    signs: dict[str, bool] = {
        "=": held == wanted,
        "!=": held != wanted,
        "LIKE": wanted in held,
        "NOT LIKE": wanted not in held,
        "IN": held in listed,
        "NOT IN": held not in listed,
        "STARTSWITH": held.startswith(wanted),
        "ENDSWITH": held.endswith(wanted),
        "ISEMPTY": not held,
        "ISNOTEMPTY": bool(held),
        ">": held > wanted,
        ">=": held >= wanted,
        "<": held < wanted,
        "<=": held <= wanted,
    }
    return signs[found["sign"]]


def _fits_all(row: dict[str, Any], groups: list[list[str]]) -> bool:
    """Whether the row fits one part of each group."""
    return all(any(_fits_part(row, part) for part in group) for group in groups)


def queried(query: Any, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows that an encoded query leaves, as the ticket system applies it."""
    parts = [
        p for p in str(query or "").split("^") if p and not p.startswith("ORDERBY")
    ]
    groups: list[list[str]] = []
    for part in parts:
        if part.startswith("OR") and groups:
            groups[-1].append(part.removeprefix("OR"))
        else:
            groups.append([part])
    return [row for row in rows if _fits_all(row, groups)]


def _only(names: Any, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows with the fields that were asked for, or whole ones."""
    listed = names.split(",") if isinstance(names, str) else list(names or ())
    wanted = {str(name).strip().strip("`") for name in listed} - {""}
    if not wanted or "*" in wanted:
        return rows
    return [{k: v for k, v in row.items() if k in wanted} for row in rows]


def _given(arguments: Mapping[str, Any], key: str) -> Any:
    """An argument that may come as JSON text."""
    value = arguments.get(key)
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


# --- mailing lists ---------------------------------------------------------


@_answers("listmonk_get_lists")
def _(s: Systems, _a: Any) -> Any:
    rows = [
        {"id": s.list_id, "name": "Customers", "subscriber_count": s.subscribers},
        {"id": s.list_id + 1, "name": "Suppliers", "subscriber_count": 12},
    ]
    return {"data": {"results": rows, "total": 2}}


@_answers("listmonk_get_list")
def _(s: Systems, _a: Any) -> Any:
    row = {"id": s.list_id, "name": "Customers", "subscriber_count": s.subscribers}
    return {"data": {**row, "optin": "double", "type": "private"}}


@_answers("listmonk_get_templates")
def _(s: Systems, _a: Any) -> Any:
    row = {"id": s.template_id, "name": "Plain letter", "is_default": True}
    return {"data": [{**row, "type": "campaign"}]}


@_answers("listmonk_get_campaigns")
def _(s: Systems, _a: Any) -> Any:
    old = {"id": 7, "name": "Winter update", "status": "finished"}
    return {"data": {"results": [old, *s.changed.get("campaigns", [])]}}


@_answers("listmonk_create_campaign")
def _(s: Systems, a: Any) -> Any:
    given = _given(a, "data")
    given = given if isinstance(given, dict) else {"body": given}
    made = {**given, "id": s.campaign_id, "status": "draft"}
    s.changed["campaigns"] = [made]
    return {"data": made}


@_answers("listmonk_get_campaign")
def _(s: Systems, _a: Any) -> Any:
    held = s.changed.get("campaigns")
    return {"data": held[0]} if held else {"message": "campaign not found"}


@_answers("listmonk_start_campaign")
def _(s: Systems, a: Any) -> Any:
    held = s.changed.get("campaigns") or [{"id": s.campaign_id}]
    held[0].update(status="scheduled", send_at=a.get("at_send_time"))
    return {"data": held[0]}


# --- alerts ----------------------------------------------------------------


def alerts(s: Systems) -> list[dict[str, Any]]:
    def alert(name: str, host: str, minutes: int) -> dict[str, Any]:
        labels = {"alertname": name, "instance": host, "severity": "warning"}
        return {
            "labels": labels,
            "startsAt": s.moment(-minutes),
            "status": {"state": "active", "silencedBy": []},
        }

    repeated = [alert(s.alert, f"media-box:{9000 + n}", 60) for n in range(s.repeats)]
    return [*repeated, alert("BackupMissing", "archive-box:9100", 400)]


@_answers("lgtm_get_alerts")
def _(s: Systems, _a: Any) -> Any:
    return alerts(s)


@_answers("lgtm_get_alert_groups")
def _(s: Systems, _a: Any) -> Any:
    *repeated, other = alerts(s)
    return [
        {"receiver": {"name": "storage-team"}, "alerts": repeated},
        {"receiver": {"name": "backup-team"}, "alerts": [other]},
    ]


@_answers("lgtm_get_silences")
def _(s: Systems, _a: Any) -> Any:
    old = {"id": "sil-old", "status": {"state": "expired"}, "comment": "maintenance"}
    return [old, *s.changed.get("silences", [])]


@_answers("lgtm_create_silence")
def _(s: Systems, a: Any) -> Any:
    s.changed["silences"] = [{**a, "id": "sil-new", "status": {"state": "active"}}]
    return {"silenceID": "sil-new"}


# --- documents -------------------------------------------------------------


@_answers("paperless_ngx_global_search")
def _(s: Systems, _a: Any) -> Any:
    found = {"id": s.document, "title": "Electricity bill March"}
    other = {"id": s.document + 9, "title": "Electricity bill February"}
    return {"total": 2, "documents": [found, other]}


@_answers("paperless_ngx_get_document")
def _(s: Systems, _a: Any) -> Any:
    return {
        "id": s.document,
        "title": "Electricity bill March",
        "correspondent": {"id": 4, "name": "City Power"},
        "tags": s.changed.get("tags", [3]),
        "content": f"Amount due {s.bill} EUR for March.",
    }


@_answers("paperless_ngx_list_tags")
def _(s: Systems, _a: Any) -> Any:
    rows = [{"id": 3, "name": "inbox"}, {"id": s.tag, "name": "electricity"}]
    return {"count": 2, "results": rows}


@_answers("paperless_ngx_bulk_edit_documents")
def _(s: Systems, _a: Any) -> Any:
    s.changed["tags"] = [3, s.tag]
    return {"result": "OK"}


# --- monitors --------------------------------------------------------------


@_answers("uptime_kuma_get_monitors")
def _(s: Systems, _a: Any) -> Any:
    kept = {"type": "http", "active": True, "interval": 60}
    return [
        {"id": s.monitor, "name": "checkout", "url": "https://checkout.test", **kept},
        {"id": s.monitor + 1, "name": "website", "url": "https://www.test", **kept},
    ]


@_answers("uptime_kuma_get_important_heartbeats")
def _(s: Systems, _a: Any) -> Any:
    beats = []
    for n in range(s.failures):
        down = {"status": 0, "time": s.moment(-90 + n * 15), "msg": "timeout"}
        up = {"status": 1, "time": s.moment(-88 + n * 15), "msg": "200 - OK"}
        beats += [{**down, "important": True}, {**up, "important": True}]
    return {str(s.monitor): beats, str(s.monitor + 1): []}


@_answers("uptime_kuma_avg_ping")
def _(s: Systems, _a: Any) -> Any:
    return {str(s.monitor): s.ping, str(s.monitor + 1): 21}


@_answers("uptime_kuma_cert_info")
def _(s: Systems, _a: Any) -> Any:
    held = {"valid": True, "certInfo": {"daysRemaining": s.certificate_days}}
    return {str(s.monitor): held}


# --- projects --------------------------------------------------------------


@_answers("plane_list_projects")
def _(s: Systems, _a: Any) -> Any:
    return {
        "results": [{"id": s.project, "name": "Workshop app", "identifier": "WORK"}]
    }


@_answers("plane_list_cycles")
def _(s: Systems, _a: Any) -> Any:
    dates = {"start_date": s.day(-12), "end_date": s.day(2)}
    return {"results": [{"id": s.cycle, "name": "Current cycle", **dates}]}


def _work(s: Systems) -> list[dict[str, Any]]:
    states = ["Done", "In progress", "In progress", "Backlog", "Backlog", "Backlog"]
    people = ["Ada", "Bela", "Ada", "", "Bela", ""]
    return [
        {
            "id": key,
            "name": f"Task {key}",
            "state": state,
            "assignee": who,
            "estimate": 3,
        }
        for key, state, who in zip(s.items, states, people, strict=True)
    ]


@_answers("plane_list_work_items")
def _(s: Systems, _a: Any) -> Any:
    return {"results": _work(s)}


@_answers("plane_list_cycle_work_items")
def _(s: Systems, _a: Any) -> Any:
    return {"results": _work(s)[:3]}


# --- incidents -------------------------------------------------------------


def incidents(s: Systems) -> list[dict[str, Any]]:
    """The incidents of the one printer; the first one is open."""
    return [_incident(s, n) for n in range(4)]


def problems(s: Systems) -> list[dict[str, Any]]:
    known = {"number": s.problem, "short_description": "Label printer firmware fault"}
    return [{**known, "cmdb_ci": "label-printer-2", "state": "Open"}]


def _asked_of(rows: list[dict[str, Any]], a: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The answer of a table: the query decides the rows, the fields what they show."""
    return _only(a.get("sysparm_fields"), queried(a.get("sysparm_query"), rows))


def _incident(s: Systems, n: int) -> dict[str, Any]:
    return {
        "number": s.incidents[n],
        "short_description": "Label printer drops its connection",
        "cmdb_ci": "label-printer-2",
        "state": "New" if n == 0 else "Closed",
        "opened_at": s.moment(-60 * 24 * 9 * n),
    }


@_answers("servicenow_get_incident")
def _(s: Systems, a: Any) -> Any:
    named = a.get("incident_id")
    rows = [row for row in incidents(s) if named in (None, "", row["number"])]
    found = _asked_of(rows, a)
    if not found:
        return {"error": {"message": "No Record found"}}
    return {"result": found[0] if named else found}


@_answers("servicenow_get_incidents")
def _(s: Systems, a: Any) -> Any:
    return {"result": _asked_of(incidents(s), a)}


@_answers("servicenow_get_table")
def _(s: Systems, a: Any) -> Any:
    tables = {"incident": incidents, "problem": problems}
    if a.get("table") not in tables:
        raise NotHeld(f"the table {a.get('table')}")
    return {"result": _asked_of(tables[a["table"]](s), a)}


@_answers("servicenow_get_problems")
def _(s: Systems, a: Any) -> Any:
    return {"result": _asked_of(problems(s), a)}


# --- leads, calendar and the books -----------------------------------------


@_answers("erpnext_list_leads")
def _(s: Systems, _a: Any) -> Any:
    names = ["Oak & Sons", "Miller Kitchens", "Harbour Cafe", "North Yard"]
    rows = zip(s.leads, names, strict=True)
    return {"data": [{"name": k, "lead_name": n, "status": "Open"} for k, n in rows]}


@_answers("erpnext_list_follow_ups")
def _(s: Systems, _a: Any) -> Any:
    held = [
        {"reference_type": "Lead", "reference_name": key, "status": "Open"}
        for key in s.leads[:2]
    ]
    return {"data": held}


@_answers("nextcloud_list_calendars")
def _(_s: Systems, _a: Any) -> Any:
    return [{"name": "Work", "url": "https://cloud.test/calendars/work/"}]


@_answers("nextcloud_list_events")
def _(s: Systems, _a: Any) -> Any:
    full = [
        {
            "summary": "Workshop",
            "start": f"{s.day(n)}T08:00",
            "end": f"{s.day(n)}T18:00",
        }
        for n in range(-s.now.weekday(), 5 - s.now.weekday())
        if n != s.free
    ]
    short = {"start": f"{s.day(s.free)}T09:00", "end": f"{s.day(s.free)}T10:00"}
    return [*full, {"summary": "Stand-up", **short}]


def books(s: Systems) -> dict[str, list[dict[str, Any]]]:
    """The unpaid invoices and the stock of the workshop, by the kind of the document."""
    late = zip(s.invoices, (21, 9, 4), s.unpaid, strict=True)
    sales = [
        {
            "name": key,
            "docstatus": 1,
            "customer": f"Customer {days}",
            "posting_date": s.day(-days - 30),
            "due_date": s.day(-days),
            "status": "Overdue",
            "outstanding_amount": debt,
        }
        for key, days, debt in late
    ]
    # Both are still to pay this month, as the question of the case says.
    owed = [
        {
            "name": key,
            "docstatus": 1,
            "supplier": "Oak Mill",
            "posting_date": s.day(-age),
            "due_date": s.due(30 - age),
            "status": "Unpaid",
            "outstanding_amount": debt,
        }
        for key, age, debt in zip(s.owed, (28, 11), s.debts, strict=True)
    ]
    stock = [
        {"item_code": code, "actual_qty": left, "projected_qty": left}
        | {"warehouse": "Main"}
        for code, left in (("OAK-BOARD", 0), ("PINE-BOARD", 240))
    ]
    return {"Sales Invoice": sales, "Purchase Invoice": owed, "Bin": stock}


@_answers("erpnext_list_documents")
def _(s: Systems, a: Any) -> Any:
    kind = str(a.get("doctype"))
    lists = {"Lead": "erpnext_list_leads", "ToDo": "erpnext_list_follow_ups"}
    if kind in lists:
        return _of(lists[kind], s)
    if kind not in books(s):
        raise NotHeld(f"documents of the kind {kind}")
    held = books(s)[kind]
    return {"data": _only(_given(a, "fields"), kept(_given(a, "filters"), held))}


@_answers("erpnext_create_document")
def _(s: Systems, a: Any) -> Any:
    s.changed["payment"] = {"name": "ACC-PAY-1", "docstatus": 0}
    given = _given(a, "data")
    return {
        "data": {**(given if isinstance(given, dict) else {}), **s.changed["payment"]}
    }


@_answers("erpnext_submit_document")
def _(_s: Systems, a: Any) -> Any:
    return {"data": {"name": a.get("name"), "docstatus": 1}}


# --- compliance ------------------------------------------------------------


@_answers("ciso_assistant_api_compliance_assessments_list")
def _(s: Systems, _a: Any) -> Any:
    held = {"id": s.assessment, "name": "Annual assessment", "status": "in_progress"}
    return {"count": 1, "results": [held]}


@_answers("ciso_assistant_api_requirement_assessments_list")
def _(s: Systems, _a: Any) -> Any:
    results = ["compliant", "non_compliant", "non_compliant", "compliant"]
    controls = [["ctl-1"], ["ctl-2"], [], []]
    rows = [
        {"requirement": key, "result": result, "applied_controls": held}
        for key, result, held in zip(s.requirements, results, controls, strict=True)
    ]
    return {"count": 4, "results": rows}


def _controls(s: Systems) -> list[dict[str, Any]]:
    return [
        {"id": "ctl-1", "name": "Backup test", "status": "active"},
        {"id": "ctl-2", "name": "Access review", "status": "to_do", "eta": s.day(30)},
    ]


@_answers("ciso_assistant_api_compliance_assessments_action_plan_list")
def _(s: Systems, _a: Any) -> Any:
    return {"count": 1, "results": _controls(s)[1:]}


@_answers("ciso_assistant_api_applied_controls_list")
def _(s: Systems, _a: Any) -> Any:
    return {"count": 2, "results": _controls(s)}


# --- evaluations -----------------------------------------------------------


@_answers("langfuse_datasets_list")
def _(s: Systems, _a: Any) -> Any:
    return {"data": [{"name": s.dataset, "id": "ds-1"}], "meta": {"totalItems": 1}}


@_answers("langfuse_datasets_get_runs")
def _(s: Systems, _a: Any) -> Any:
    rows = [
        {"name": "run-early", "datasetName": s.dataset, "createdAt": s.moment(-9000)},
        {"name": "run-later", "datasetName": s.dataset, "createdAt": s.moment(-900)},
    ]
    return {"data": rows, "meta": {"totalItems": 2}}


@_answers("langfuse_datasets_get_run")
def _(s: Systems, a: Any) -> Any:
    late = "later" in json.dumps(dict(a))
    rows = [
        {"datasetItemId": f"question-{n}", "traceId": f"{key}-{'b' if late else 'a'}"}
        for n, key in enumerate(s.traces, 1)
    ]
    return {"name": "run-later" if late else "run-early", "datasetRunItems": rows}


@_answers("langfuse_scores_get_many")
def _(s: Systems, a: Any) -> Any:
    early, later = (0.91, 0.62, 0.70), (0.93, 0.38, 0.72)
    rows = [
        {"traceId": f"{key}-{run}", "name": "correctness", "value": values[n]}
        for run, values in (("a", early), ("b", later))
        for n, key in enumerate(s.traces)
    ]
    asked = json.dumps(dict(a))
    named = [row for row in rows if str(row["traceId"]) in asked]
    return {"data": named or rows, "meta": {"totalItems": len(named or rows)}}


# --- vault -----------------------------------------------------------------


@_answers("vaultwarden_maintenance_plan_deduplication")
def _(s: Systems, a: Any) -> Any:
    exact = [{"keep": s.vault[0], "drop": [s.vault[1], s.vault[2]]}]
    near = [{"keep": s.vault[3], "drop": [s.vault[4]]}] if a.get("loose") else []
    groups = [*exact, *near]
    copies = sum(len(group["drop"]) for group in groups)
    return {
        "scanned": s.scanned,
        "loose": bool(a.get("loose")),
        "duplicate_groups": len(groups),
        "extra_copies": copies,
        "groups": groups,
    }


@_answers("vaultwarden_maintenance_apply_deduplication")
def _(_s: Systems, _a: Any) -> Any:
    return {"trashed": 2, "duplicate_groups": 1}


# --- chat ------------------------------------------------------------------


@_answers("mattermost_get_team_by_name")
def _(_s: Systems, a: Any) -> Any:
    return {"id": "team-platform", "name": str(a.get("team_name"))}


@_answers("mattermost_get_channel_by_name")
def _(s: Systems, a: Any) -> Any:
    tool = "mattermost_get_channel_by_name_for_team_name"
    return _of(tool, s, channel_name=a.get("channel_name"))


@_answers("mattermost_get_channel_by_name_for_team_name")
def _(_s: Systems, a: Any) -> Any:
    name = str(a.get("channel_name"))
    return {"id": f"ch-{name}", "name": name, "team_id": "team-platform"}


@_answers("mattermost_get_posts_for_channel")
def _(s: Systems, _a: Any) -> Any:
    said = [
        f"The storage move {s.ticket} is planned for tonight.",
        f"Login was slow for {s.outage_minutes} minutes this morning; it is solved.",
        "Please update the on-call list before Friday.",
    ]
    posts = {
        f"post-{n}": {
            "id": f"post-{n}",
            "user_id": f"user-{n}",
            "message": text,
            "create_at": int(s.at(minutes).timestamp() * 1000),
        }
        for n, (text, minutes) in enumerate(zip(said, s.said_at, strict=True), 1)
    }
    return {"order": list(posts), "posts": posts}


@_answers("mattermost_create_post")
def _(_s: Systems, a: Any) -> Any:
    return {"id": "post-new", "channel_id": a.get("channel_id")}


# --- code host -------------------------------------------------------------


@_answers("github_get_pull_requests")
def _(s: Systems, _a: Any) -> Any:
    def pull(number: int, title: str, **more: Any) -> dict[str, Any]:
        head = {"ref": f"change-{number}", "sha": f"sha{number}"}
        kept = {"state": "open", "draft": False, "mergeable_state": "clean"}
        return {"number": number, "title": title, "head": head, **kept, **more}

    return [
        pull(s.issue, "Round totals to the cent"),
        pull(s.issue + 1, "Rewrite the ledger", mergeable_state="dirty"),
    ]


@_answers("github_list_check_runs_for_ref")
def _(_s: Systems, _a: Any) -> Any:
    runs = [{"name": n, "conclusion": "success"} for n in ("tests", "types")]
    return {"total_count": 2, "check_runs": runs}


@_answers("github_merge_pull_request")
def _(_s: Systems, a: Any) -> Any:
    return {"merged": True, "message": f"Pull request {a.get('number')} merged"}


@_answers("github_create_issue")
def _(s: Systems, a: Any) -> Any:
    return {"number": s.issue, "title": a.get("title"), "state": "open"}


@_answers("github_get_org_members")
def _(_s: Systems, _a: Any) -> Any:
    return [{"login": "jdoe-dsgn", "id": 5}, {"login": "studio-lead", "id": 6}]


@_answers("github_remove_organization_member")
def _(_s: Systems, a: Any) -> Any:
    return {"removed": a.get("username")}


# --- trading ---------------------------------------------------------------


@_answers("emerald_exchange_get_positions")
def _(s: Systems, _a: Any) -> Any:
    return [
        {"symbol": "HRBR", "qty": 40, "market_value": 8200.0, "paper": True},
        {"symbol": "OAKW", "qty": 15, "market_value": 2100.0, "paper": True},
    ]


@_answers("emerald_exchange_get_quote")
def _(s: Systems, a: Any) -> Any:
    price = s.price if a.get("symbol") == "HRBR" else "140.00"
    return {"symbol": a.get("symbol"), "last": price, "as_of": s.moment(-2)}


@_answers("emerald_exchange_get_stock_news")
def _(s: Systems, _a: Any) -> Any:
    row = {"headline": s.headline, "symbols": ["HRBR"], "created_at": s.moment(-300)}
    return {"news": [row], "next_page_token": None}


# --- hosts -----------------------------------------------------------------


@_answers("sm_system_system_health_check")
def _(s: Systems, _a: Any) -> Any:
    disk = {"mount": "/srv", "used_percent": s.disk}
    unit = {"name": "media-indexer", "state": "failed"}
    return {"host": "media-box", "status": "degraded", "disks": [disk], "units": [unit]}


@_answers("docker_list_containers")
def _(s: Systems, _a: Any) -> Any:
    return [
        {"name": s.container, "state": "restarting", "restarts": 14},
        {"name": "player", "state": "running", "restarts": 0},
    ]


@_answers("sm_service_restart_service")
def _(_s: Systems, a: Any) -> Any:
    return {"service": a.get("service_name"), "result": "restarted", "state": "active"}


# --- accounts --------------------------------------------------------------


def _account(s: Systems) -> dict[str, Any]:
    names = {"firstName": "Jo", "lastName": "Doe"}
    return {"id": s.person, "username": "jdoe-design", "enabled": True, **names}


@_answers("keycloak_list_users")
def _(s: Systems, _a: Any) -> Any:
    return [_account(s)]


@_answers("keycloak_get_user")
def _(s: Systems, _a: Any) -> Any:
    return _account(s)


@_answers("keycloak_delete_user")
def _(_s: Systems, a: Any) -> Any:
    return {"deleted": a.get("user_id")}


# --- the web ---------------------------------------------------------------


@_answers("web_search")
def _(s: Systems, a: Any) -> Any:
    found = {
        "title": "Lanternflow features",
        "url": "https://lanternflow.test/features",
    }
    row = {**found, "content": f"Lanternflow offers {s.feature}."}
    return {"query": a.get("query"), "results": [row]}


@_answers("web_fetch")
def _(s: Systems, a: Any) -> Any:
    url = (a.get("request") or {}).get("url") or "https://lanternflow.test/features"
    text = f"# Lanternflow\n\nLanternflow offers {s.feature}. It runs in one region."
    page = {
        "kind": "page",
        "url": url,
        "canonical_url": url,
        "final_url": url,
        "status": 200,
        "content_type": "text/html",
        "byte_count": len(text),
        "content_digest": hashlib.sha256(text.encode()).hexdigest(),
        "retrieved_at": s.moment(0),
        "text_markdown": text,
        "backend": "webarchiver",
    }
    return {"result": page}


# --- other reads that hold the same data -----------------------------------


def _of(tool: str, s: Systems, **arguments: Any) -> Any:
    return ANSWERS[tool](s, arguments)


def _one(rows: list[dict[str, Any]], key: str, value: Any) -> dict[str, Any]:
    """The row with this value; a system that has none says so."""
    found = [row for row in rows if str(row[key]) == str(value)]
    return found[0] if found else {"error": "not found"}


@_answers("uptime_kuma_get_heartbeats")
def _(s: Systems, _a: Any) -> Any:
    return _of("uptime_kuma_get_important_heartbeats", s)


@_answers("uptime_kuma_get_monitor_beats")
def _(s: Systems, a: Any) -> Any:
    return _of("uptime_kuma_get_heartbeats", s).get(str(a.get("id_")), [])


@_answers("uptime_kuma_get_monitor")
def _(s: Systems, a: Any) -> Any:
    return _one(_of("uptime_kuma_get_monitors", s), "id", a.get("id_"))


@_answers("uptime_kuma_get_monitor_status")
def _(_s: Systems, _a: Any) -> Any:
    return 1


@_answers("uptime_kuma_service_health")
def _(s: Systems, _a: Any) -> Any:
    seen = {"status": 1, "last_check": s.moment(-1)}
    monitors = _of("uptime_kuma_get_monitors", s)
    rows = [{"id": str(m["id"]), "name": m["name"], **seen} for m in monitors]
    return {"result": rows}


@_answers("paperless_ngx_list_documents")
def _(s: Systems, _a: Any) -> Any:
    found = _of("paperless_ngx_global_search", s)["documents"]
    whole = {**_of("paperless_ngx_get_document", s), "tags": s.changed.get("tags", [3])}
    return {"count": 2, "results": [whole, {**found[1], "tags": [3, s.tag]}]}


@_answers("lgtm_get_silence")
def _(s: Systems, a: Any) -> Any:
    return _one(_of("lgtm_get_silences", s), "id", a.get("silence_id"))


@_answers("plane_retrieve_project")
def _(s: Systems, a: Any) -> Any:
    return _one(_of("plane_list_projects", s)["results"], "id", a.get("project_id"))


@_answers("plane_retrieve_cycle")
def _(s: Systems, a: Any) -> Any:
    return _one(_of("plane_list_cycles", s)["results"], "id", a.get("cycle_id"))


@_answers("plane_retrieve_work_item")
def _(s: Systems, a: Any) -> Any:
    return _one(_work(s), "id", a.get("work_item_id"))


@_answers("listmonk_get_template")
def _(s: Systems, a: Any) -> Any:
    return _one(_of("listmonk_get_templates", s)["data"], "id", a.get("template_id"))


@_answers("listmonk_get_campaign_preview")
def _(s: Systems, _a: Any) -> Any:
    held = _of("listmonk_get_campaign", s).get("data")
    return held["body"] if held and "body" in held else {"message": "not found"}


@_answers("github_get_pull_request")
def _(s: Systems, a: Any) -> Any:
    return _one(_of("github_get_pull_requests", s), "number", a.get("number"))


@_answers("github_get_combined_status_for_ref")
def _(s: Systems, a: Any) -> Any:
    checks = _of("github_list_check_runs_for_ref", s)["check_runs"]
    held = [{"context": c["name"], "state": c["conclusion"]} for c in checks]
    return {"state": "success", "sha": a.get("ref"), "statuses": held}


@_answers("github_get_organization_membership")
def _(s: Systems, a: Any) -> Any:
    found = _one(_of("github_get_org_members", s), "login", a.get("username"))
    return (
        {"state": "active", "role": "member", "user": found} if "id" in found else found
    )


@_answers("langfuse_datasets_get")
def _(s: Systems, _a: Any) -> Any:
    return dict(_of("langfuse_datasets_list", s)["data"][0])


@_answers("langfuse_trace_get")
def _(s: Systems, a: Any) -> Any:
    trace = str(a.get("trace_id"))
    return {
        "id": trace,
        "scores": _of("langfuse_scores_get_many", s, trace_id=trace)["data"],
    }


@_answers("emerald_exchange_get_account_positions")
def _(s: Systems, _a: Any) -> Any:
    return _of("emerald_exchange_get_positions", s)


@_answers("emerald_exchange_get_stock_quote")
def _(s: Systems, a: Any) -> Any:
    return _of("emerald_exchange_get_quote", s, symbol=a.get("symbol"))


@_answers("sm_disk_get_disk_usage")
def _(s: Systems, _a: Any) -> Any:
    return _of("sm_system_system_health_check", s)["disks"]


@_answers("sm_disk_get_disk_space_report")
def _(s: Systems, _a: Any) -> Any:
    return _of("sm_system_system_health_check", s)["disks"]


@_answers("web_render")
def _(s: Systems, a: Any) -> Any:
    page = _of("web_fetch", s, request={"url": a.get("url")})["result"]
    return {"url": page["url"], "status": 200, "html": page["text_markdown"]}


@_answers("web_extract")
def _(s: Systems, a: Any) -> Any:
    return _of("web_fetch", s, **a)
