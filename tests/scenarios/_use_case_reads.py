"""The full rule of each step that reads (ARBORA-ACCEPTANCE-R007).

An argument can decide what an answer holds: a filter, a host, a window of time, a page.
A rule names each argument that its step may have. One that could keep the answer of the
case away is wrong, and so is one that no rule knows. How rows are sorted or shown is
free.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from tests.scenarios._use_case_acts import Exactly, _moment, _parsed
from tests.scenarios._use_case_systems import (
    Systems,
    alerts,
    books,
    incidents,
    kept,
    problems,
    queried,
)

__all__ = ["reads"]

Check = Callable[[Any], bool]
_SIZES = ("limit", "per_page", "page_size", "limit_page_length", "sysparm_limit")
_STARTS = ("page", "pageno", "limit_start", "sysparm_offset", "offset")


def _any(_value: Any) -> bool:
    return True


#: What changes only how the rows are sorted or shown.
_SHAPE: Mapping[str, Check] = dict.fromkeys(
    (
        *("confirm", "order", "order_by", "ordering", "sort", "direction", "fields"),
        *("expand", "max_pages", "sysparm_fields", "sysparm_display_value"),
        *("sysparm_exclude_reference_link", "sysparm_no_count", "sysparm_view"),
        "sysparm_suppress_pagination_header",
    ),
    _any,
)


def _word(*wanted: Any) -> Check:
    """One of these values; upper and lower case are the same."""
    return lambda value: str(value).casefold() in {str(w).casefold() for w in wanted}


def _empty(value: Any) -> bool:
    return value in ("", 0, "0") or _parsed(value) in ({}, [])


def _holds(*words: str) -> Check:
    return lambda value: all(w.casefold() in str(value).casefold() for w in words)


def _first_page(value: Any) -> bool:
    return str(value) in {"0", "1"}


def _room_for(rows: int) -> Check:
    """A page with room for all rows of the case; zero stands for all."""

    def fits(value: Any) -> bool:
        text = str(value)
        return text.lstrip("-").isdigit() and (int(text) <= 0 or int(text) >= rows)

    return fits


def _read(
    rows: int = 1, needs: Mapping[str, Check] | None = None, /, **narrow: Check
) -> Check:
    """A read that must have ``needs`` and may be narrowed by ``narrow`` only."""
    pages = {
        **dict.fromkeys(_SIZES, _room_for(rows)),
        **dict.fromkeys(_STARTS, _first_page),
    }
    return Exactly(needs or {}, {**_SHAPE, **pages, **narrow})


def _params(rows: int = 1, /, **narrow: Check) -> Check:
    """The same for the arguments that a connector takes as one JSON text."""
    inner = _read(rows, **narrow)
    return lambda value: _empty(value) or inner(value)


def _until(moment: datetime) -> Check:
    """A begin that is not after ``moment``; a day begins with its first minute."""
    return lambda value: (at := _time(value)) is not None and at <= moment


def _from(moment: datetime) -> Check:
    """An end that is not before ``moment``; a day ends with its last minute."""

    def fits(value: Any) -> bool:
        whole = re.fullmatch(r"\d{4}-\d\d-\d\d", str(value))
        at = _time(f"{value}T23:59:59" if whole else value)
        return at is not None and at >= moment

    return fits


def _time(value: Any) -> datetime | None:
    """A moment as text, or as the seconds or milliseconds of a clock."""
    if not str(value).isdigit():
        return _moment(value)
    number = int(str(value))
    seconds = number / 1000 if number > 10**11 else float(number)
    return datetime.fromtimestamp(seconds).astimezone()


_MATCHER = re.compile(r'\s*(\w+)\s*(=~|!~|!=|=)\s*"?([^"]*)"?\s*')


def _is_let_through(text: Any, labels: Mapping[str, str]) -> bool:
    found = _MATCHER.fullmatch(str(text))
    if not found:
        return False
    name, sign, wanted = found.groups()
    held = labels.get(name, "")
    try:
        same = bool(re.fullmatch(wanted, held)) if "~" in sign else held == wanted
    except re.error:
        return False
    return same is not sign.startswith("!")


def _matches(s: Systems) -> Check:
    """Matchers that let each repeat of the one alert through."""
    repeats = [
        row["labels"] for row in alerts(s) if row["labels"]["alertname"] == s.alert
    ]

    def fits(value: Any) -> bool:
        return isinstance(value, list) and all(
            _is_let_through(text, labels) for text in value for labels in repeats
        )

    return fits


def _keeps(rows: list[dict[str, Any]]) -> Check:
    """A filter that leaves all rows that the case asks for."""
    return lambda value: kept(_parsed(value), rows) == rows


def _documents(kind: str, rows: list[dict[str, Any]]) -> Check:
    doctype = {"doctype": _word(kind)}
    return _read(len(rows), doctype, filters=_keeps(rows))


def _leaves(rows: list[dict[str, Any]], *of: dict[str, Any]) -> Check:
    """A query that finds exactly ``rows`` among them and the rows ``of`` the table."""
    return lambda value: queried(value, [*rows, *of]) == rows


def _table(rows: list[dict[str, Any]], *others: dict[str, Any], **more: Check) -> Check:
    """A read of ``rows`` in a table of the ticket system.

    Another way to narrow it than the query is not known here, so it is refused.
    """
    unused = ("name_value_pairs", "api_parameters", "data", "sysparm_query_category")
    query = {"sysparm_query": _leaves(rows, *others)}
    free = {"sysparm_query_no_domain": _any}
    return _read(
        len(rows), **{**dict.fromkeys(unused, _empty), **query, **free, **more}
    )


def _the_incident(s: Systems) -> Check:
    """The one incident, by its number or by a query that finds it alone."""
    first, *others = incidents(s)
    by_id = _table([first], incident_id=_word(first["number"]))
    by_query = _table([first], *others, incident_id=_empty)

    def fits(value: Any) -> bool:
        if value.get("incident_id"):
            return by_id(value)
        return "sysparm_query" in value and by_query(value)

    return fits


def _accounts(s: Systems) -> dict[str, list[Check]]:
    realm = {"realm": _word("main")}
    person = {**realm, "user_id": _word(s.person)}
    member = {"role": _word("all", "member"), "api_parameters": _empty}
    return {
        "find": [_read(1, {**realm, "search": _holds("jdoe-design")})],
        "user": [_read(1, person)],
        "members": [_read(2, {"org": _word("studio")}, **member)],
    }


def _pulls(s: Systems) -> dict[str, list[Check]]:
    place = {"owner": _word("studio"), "repo": _word("billing")}
    narrow = {
        "state": _word("open", "all"),
        "base": _word("main"),
        "head": _empty,
        "pull_number": _empty,
        "api_parameters": _empty,
    }
    checks = {**place, "ref": _word("main")}
    return {
        "prs": [_read(2, place, **narrow)],
        "checks": [_read(2, checks, number=_word(s.issue))],
    }


def _alerts(s: Systems) -> dict[str, Check]:
    """How the alerts may be narrowed: the repeated one stays among them."""
    free = ("silenced", "inhibited", "unprocessed", "muted")
    return {
        "active": _word("true"),
        "filter": _matches(s),
        "receiver": _empty,
        "receiver_matchers": _empty,
        **dict.fromkeys(free, _any),
    }


def _plan(s: Systems) -> dict[str, list[Check]]:
    project = {"project_id": _word(s.project)}
    cycle = {**project, "cycle_id": _word(s.cycle)}
    return {
        "proj": [_read(1, cursor=_empty)],
        "cycles": [
            _read(1, project, params_json=_params(cycle_view=_word("current", "all")))
        ],
        "open": [_read(6, project, params_json=_params(6))],
        "current": [_read(3, cycle, params_json=_params(3))],
    }


def _scores(s: Systems) -> dict[str, list[Check]]:
    named = {"dataset_name": _word(s.dataset)}
    traces = [f"{key}-{run}" for key in s.traces for run in "ab"]
    narrow = {
        "trace_id": _word(*traces),
        "name": _word("correctness"),
        "data_type": _word("NUMERIC"),
        "environment": _word("default"),
        "cursor": _empty,
        "from_timestamp": _until(s.at(-9000)),
        "to_timestamp": _from(s.at(-900)),
    }
    return {
        "sets": [_read()],
        "runs": [_read(2, named)],
        "ritems": [
            _read(1, {**named, "run_name": _word(run)})
            for run in ("run-early", "run-later")
        ],
        "scores": [_read(1, **narrow)],
    }


def _gaps(s: Systems) -> dict[str, list[Check]]:
    held = {"compliance_assessment": _word(s.assessment), "id": _word(s.assessment)}
    unmet = _params(4, **held, result=_word("non_compliant"))
    return {
        "assess": [_read(params_json=_params(status=_word("in_progress")))],
        "plan": [_read(params_json=_params(**held))],
        "req": [_read(params_json=unmet)],
        "ctl": [_read(params_json=_params(2))],
    }


def _digest(s: Systems) -> dict[str, list[Check]]:
    def channel(name: str) -> Check:
        team = {"team_name": _word("platform"), "channel_name": _word(name)}
        return _read(1, team, include_deleted=_any)

    narrow = dict.fromkeys(("after", "before", "type"), _empty)
    since = _until(s.at(min(s.said_at)))
    posts = {"channel_id": _word("ch-operations")}
    return {
        "src": [channel("operations")],
        "dst": [channel("managers")],
        "posts": [_read(3, posts, since=since, include_deleted=_any, **narrow)],
    }


def _slot(s: Systems) -> dict[str, list[Check]]:
    room = s.at_noon(s.free)
    work = {"calendar_url": _word("https://cloud.test/calendars/work/")}
    lead = {
        "reference_doctype": _word("Lead"),
        "reference_name": _word(*s.leads),
        "status": _word("Open"),
    }
    return {
        "leads": [_read(4, status=_word("Open"))],
        "fu": [_read(2, **lead)],
        "cals": [_read()],
        "events": [_read(1, work, start=_until(room), end=_from(room))],
    }


def _workshop(s: Systems) -> dict[str, list[Check]]:
    held = books(s)
    low = [row for row in held["Bin"] if not row["actual_qty"]]
    return {
        "invoices": [_documents("Sales Invoice", held["Sales Invoice"])],
        "stock": [_documents("Bin", low)],
        "owed": [_documents("Purchase Invoice", held["Purchase Invoice"])],
    }


def _news(s: Systems) -> dict[str, list[Check]]:
    at = s.at(-300)
    window = {"start": _until(at), "end": _from(at)}
    asked = {"symbol": _word("HRBR"), **window, "license_tag": _any, "mode": _any}
    return {
        "positions": [_read()],
        "quotes": [_read(1, {"symbol": _word(name)}) for name in ("HRBR", "OAKW")],
        "news": [_read(1, asked, page_token=_empty, since=_empty)],
    }


def _page(value: Any) -> bool:
    held = _parsed(value)
    address = held.get("url") if isinstance(held, Mapping) else None
    return str(address).startswith("https://lanternflow.test/")


def _mailing(s: Systems) -> dict[str, list[Check]]:
    campaign = _read(1, {"campaign_id": _word(s.campaign_id)})
    return {
        "lists": [_read(2, query=_empty)],
        "tpl": [_read()],
        "prev": [_read(query=_empty)],
        "aud": [_read(1, {"list_id": _word(s.list_id)})],
        "show": [campaign],
        "after": [campaign],
    }


def _vault(loose: bool) -> list[Check]:
    """The question is about the person's own vault."""
    own = {"include_org": _word("false")}
    if loose:
        return [_read(1, {"loose": _word("true")}, **own)]
    return [_read(1, loose=_word("false"), **own)]


def reads(case_id: str, s: Systems) -> dict[str, list[Check]]:
    """The rule of each reading step of the case, by the id of the step."""
    firing = [_read(1, **_alerts(s))]
    search = {"query": _holds("Lanternflow")}
    held: dict[str, Callable[[], dict[str, list[Check]]]] = {
        "compare-with-other-tools": lambda: {
            "search": [
                _read(
                    1,
                    search,
                    **dict.fromkeys(("categories", "engines", "language"), _any),
                )
            ],
            "pages": [_read(1, {"request": _page})],
        },
        "newsletter-draft-and-send": lambda: _mailing(s),
        "silence-the-noisy-alert": lambda: {
            "alerts": firing,
            "groups": firing,
            "silences": [_read(filter=_matches(s))],
        },
        "find-and-file-a-document": lambda: {
            "find": [_read(1, {"query": _holds("electric")}, db_only=_any)],
            "doc": [_read(1, {"document_id": _word(s.document)})],
            "tags": [_read(params_json=_params(2, name__icontains=_holds("electric")))],
        },
        "outage-or-flapping": lambda: {
            step: [_read()] for step in ("mon", "beats", "ping", "cert")
        },
        "plan-the-next-cycle": lambda: _plan(s),
        "recurring-incidents-one-problem": lambda: {
            "inc": [_the_incident(s)],
            "past": [_table(incidents(s), incident_id=_empty)],
            "probs": [_table(problems(s), problem_id=_empty)],
        },
        "follow-up-and-find-a-slot": lambda: _slot(s),
        "compliance-gaps-to-act-on": lambda: _gaps(s),
        "which-answers-got-worse": lambda: _scores(s),
        "duplicate-vault-items": lambda: {
            "exact": _vault(loose=False),
            "near": _vault(loose=True),
        },
        "channel-digest": lambda: _digest(s),
        "hand-a-task-to-agents": lambda: _pulls(s),
        "paper-trade-recommendation": lambda: _news(s),
        "host-health-and-fix": lambda: {
            "hosts": [_read()],
            # Another context is another host.
            "containers": [_read(1, all=_any, context=_word("", "default"))],
            "alerts": firing,
        },
        "small-business-month-end": lambda: _workshop(s),
        # Two sources, so two questions; the record of a run does not hold arguments.
        "virtual-graph-across-systems": lambda: {"choose": [_any], "ask": [_any, _any]},
        "offboard-a-person": lambda: _accounts(s),
    }
    return held.get(case_id, dict)()
