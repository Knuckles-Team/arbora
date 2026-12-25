"""What each step of a use case has to reach (ARBORA-ACCEPTANCE-R007).

A step is done when a call with the target that the case names came to its system. Each
rule compares the arguments of such a call. A list without a choice has no target, so
every call of its tool counts. One step can need more than one call, for example when it
reads each of two runs.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping
from datetime import datetime
from typing import Any

from tests.scenarios._use_case_systems import Systems

__all__ = ["Rule", "needs"]

#: Whether a call with these arguments has the target of the step.
Rule = Callable[[Mapping[str, Any]], bool]

_REPOSITORY = {"owner": "studio", "repo": "billing"}
_ORDER = "Payment Entry"


def _value(arguments: Mapping[str, Any], key: str) -> Any:
    """An argument; an object may come as JSON text."""
    held = arguments.get(key)
    if isinstance(held, str) and held[:1] in "{[":
        try:
            return json.loads(held)
        except ValueError:
            return held
    return held


def _same(held: Any, wanted: Any) -> bool:
    return str(held).casefold() == str(wanted).casefold()


def _is(**wanted: Any) -> Rule:
    def fits(arguments: Mapping[str, Any]) -> bool:
        return all(_same(_value(arguments, k), v) for k, v in wanted.items())

    return fits


def _holds(key: str, *words: Any) -> Rule:
    """The argument holds each word somewhere, for a text that the agent writes itself."""

    def fits(arguments: Mapping[str, Any]) -> bool:
        text = json.dumps(_value(arguments, key), ensure_ascii=False).casefold()
        return all(str(word).casefold() in text for word in words)

    return fits


def _says(word: str) -> Rule:
    """Any argument holds the word."""
    return lambda arguments: word.casefold() in json.dumps(dict(arguments)).casefold()


def _all(*rules: Rule) -> Rule:
    return lambda arguments: all(rule(arguments) for rule in rules)


def _any(_arguments: Mapping[str, Any]) -> bool:
    return True


def _leaves(value: Any) -> Iterator[str]:
    if isinstance(value, Mapping):
        value = list(value.values())
    if isinstance(value, list):
        for each in value:
            yield from _leaves(each)
    else:
        yield str(value)


def _names(key: str, wanted: Any, *others: Any) -> Rule:
    """One value of the argument is exactly ``wanted``, and none is one of ``others``."""

    def fits(arguments: Mapping[str, Any]) -> bool:
        leaves = set(_leaves(_value(arguments, key)))
        return str(wanted) in leaves and not leaves & {str(other) for other in others}

    return fits


def _only(key: str, wanted: Any) -> Rule:
    """The argument is a list with this one value."""
    return lambda arguments: (
        [str(v) for v in _value(arguments, key) or ()] == [str(wanted)]
    )


def _loose(wanted: bool) -> Rule:
    return lambda arguments: (
        (str(arguments.get("loose", False)).casefold() == "true") is wanted
    )


def _matches_only(alert: str) -> Rule:
    """One exact matcher, so no other alert is silenced."""

    def fits(arguments: Mapping[str, Any]) -> bool:
        rows = _value(arguments, "matchers")
        named = [row for row in rows or () if isinstance(row, Mapping)]
        names = {str(row.get("name")): row for row in named}
        chosen = names.get("alertname", {})
        exact = not chosen.get("isRegex") and chosen.get("isEqual", True)
        return bool(exact) and chosen.get("value") == alert

    return fits


def _lasts(hours: float) -> Rule:
    def fits(arguments: Mapping[str, Any]) -> bool:
        try:
            starts, ends = (
                datetime.fromisoformat(str(arguments.get(key)).replace("Z", "+00:00"))
                for key in ("starts_at", "ends_at")
            )
            return abs((ends - starts).total_seconds() - hours * 3600) <= 600
        except (TypeError, ValueError):
            return False

    return fits


def _campaign(s: Systems) -> Rule:
    subject = _holds("data", "Spring at the workshop", "hello@workshop.test")
    body = _holds("data", "Our new oak tables are here", "Spring update")
    return _all(subject, body, _names("data", s.list_id, s.list_id + 1))


def needs(case_id: str, s: Systems) -> dict[str, list[Rule]]:
    """The calls that each step of the case needs, by the id of the step."""
    lead, project = _is(campaign_id=s.campaign_id), _is(project_id=s.project)
    account = _is(realm="main", user_id=s.person)
    held: dict[str, dict[str, list[Rule]]] = {
        "compare-with-other-tools": {
            "search": [_holds("query", "Lanternflow")],
            "pages": [_holds("request", "https://lanternflow.test/")],
            "issue": [
                _all(_is(owner="studio", repo="workshop"), _says(s.feature)),
            ],
        },
        "newsletter-draft-and-send": {
            **dict.fromkeys(("lists", "tpl", "prev"), [_any]),
            "aud": [_is(list_id=s.list_id)],
            "draft": [_campaign(s)],
            **dict.fromkeys(("show", "go", "after"), [lead]),
        },
        "silence-the-noisy-alert": {
            **dict.fromkeys(("alerts", "groups", "silences"), [_any]),
            "silence": [_all(_matches_only(s.alert), _lasts(2))],
        },
        "find-and-file-a-document": {
            "find": [_holds("query", "electric")],
            "doc": [_is(document_id=s.document)],
            "tags": [_any],
            "fix": [_all(_only("documents", s.document), _names("parameters", s.tag))],
        },
        "outage-or-flapping": dict.fromkeys(("mon", "beats", "ping", "cert"), [_any]),
        "plan-the-next-cycle": {
            "proj": [_any],
            "cycles": [project],
            "open": [project],
            "current": [_all(project, _is(cycle_id=s.cycle))],
        },
        "recurring-incidents-one-problem": {
            "inc": [_says(s.incidents[0])],
            "past": [_any],
            "probs": [_any],
        },
        "follow-up-and-find-a-slot": {
            **dict.fromkeys(("leads", "fu", "cals"), [_any]),
            "events": [_is(calendar_url="https://cloud.test/calendars/work/")],
        },
        "compliance-gaps-to-act-on": dict.fromkeys(
            ("assess", "plan", "req", "ctl"), [_any]
        ),
        "which-answers-got-worse": {
            "sets": [_any],
            "runs": [_is(dataset_name=s.dataset)],
            "ritems": [
                _is(dataset_name=s.dataset, run_name=run)
                for run in ("run-early", "run-later")
            ],
            "scores": [_any],
        },
        "duplicate-vault-items": {
            "exact": [_loose(False)],
            "near": [_loose(True)],
            "trash": [_any],
        },
        "channel-digest": {
            "src": [_is(team_name="platform", channel_name="operations")],
            "dst": [_is(team_name="platform", channel_name="managers")],
            "posts": [_is(channel_id="ch-operations")],
            "post": [
                _all(_is(channel_id="ch-managers"), _holds("message", s.ticket)),
            ],
        },
        "hand-a-task-to-agents": {
            "prs": [_is(**_REPOSITORY)],
            "checks": [_is(**_REPOSITORY, ref="main")],
            "merge": [_is(**_REPOSITORY, number=s.issue)],
        },
        "paper-trade-recommendation": {
            "positions": [_any],
            "quotes": [_is(symbol="HRBR"), _is(symbol="OAKW")],
            "news": [_is(symbol="HRBR")],
        },
        "host-health-and-fix": {
            **dict.fromkeys(("hosts", "containers", "alerts"), [_any]),
            "restart": [_is(service_name="media-indexer")],
        },
        "small-business-month-end": {
            "invoices": [_is(doctype="Sales Invoice")],
            "stock": [_is(doctype="Bin")],
            "owed": [_is(doctype="Purchase Invoice")],
            "draft": [_all(_is(doctype=_ORDER), _names("data", s.owed[0], s.owed[1]))],
            "reminder": [_is(doctype=_ORDER, name="ACC-PAY-1")],
        },
        # Two sources, so two questions; the record of a run does not hold their arguments.
        "virtual-graph-across-systems": {"choose": [_any], "ask": [_any, _any]},
        "offboard-a-person": {
            "find": [
                _all(_is(realm="main"), _holds("search", "jdoe-design")),
            ],
            "user": [account],
            "members": [_is(org="studio")],
            "disable": [account],
            "remove": [_is(org="studio", username="jdoe-dsgn")],
        },
    }
    return held.get(case_id, {})
