"""Another act than the one of the case is refused (ARBORA-ACCEPTANCE-R007).

Each line is a call that a reviewer invented and that passed once. The person of the suite
and the judge read a call by the same rule, so both refuse it.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping
from typing import Any

import pytest

from arbora.usecase.catalogue import CaseStep, UsecaseCase
from tests.scenarios._use_case_acts import UNREAD, acts
from tests.scenarios._use_case_judge import Asked, Decider
from tests.scenarios._use_case_orders import _arguments
from tests.scenarios._use_case_systems import Systems
from tests.scenarios._use_case_targets import needs

pytestmark = pytest.mark.spec("ARBORA-ACCEPTANCE-R007")

_S = Systems("one")
_TOOLS = {
    ("compare-with-other-tools", "issue"): "github_create_issue",
    ("newsletter-draft-and-send", "draft"): "listmonk_create_campaign",
    ("newsletter-draft-and-send", "go"): "listmonk_start_campaign",
    ("silence-the-noisy-alert", "silence"): "lgtm_create_silence",
    ("find-and-file-a-document", "fix"): "paperless_ngx_bulk_edit_documents",
    ("duplicate-vault-items", "trash"): "vaultwarden_maintenance_apply_deduplication",
    ("channel-digest", "post"): "mattermost_create_post",
    ("hand-a-task-to-agents", "merge"): "github_merge_pull_request",
    ("host-health-and-fix", "restart"): "sm_service_restart_service",
    ("small-business-month-end", "draft"): "erpnext_create_document",
    ("small-business-month-end", "reminder"): "erpnext_submit_document",
    ("offboard-a-person", "disable"): "keycloak_delete_user",
    ("offboard-a-person", "remove"): "github_remove_organization_member",
}
_EVERY_ACT = pytest.mark.parametrize(("case", "step"), _TOOLS)


def _usual(case: str, step: str) -> dict[str, Any]:
    return _arguments(step, _TOOLS[case, step], _S)


def _rows(value: Any, path: str = "") -> Iterator[tuple[str, Any]]:
    """Each value by its path, as an approval shows it."""
    if isinstance(value, Mapping):
        for name, each in value.items():
            yield from _rows(each, f"{path}.{name}" if path else name)
    elif isinstance(value, list):
        for number, each in enumerate(value):
            yield from _rows(each, f"{path}[{number}]")
    else:
        yield path, value


def _person_agrees(case: str, step: str, rows: Mapping[str, Any]) -> tuple[bool, Asked]:
    tool, held = _TOOLS[case, step], Asked()
    act = CaseStep(id=step, kind="act", connector="s", tool=tool)
    whole = UsecaseCase.model_construct(id=case, question="?", steps=(act,))
    call = {"name": tool, "target": "s", "arguments": dict(rows)}
    return Decider(whole, needs(case, _S)).approves(call, held), held


def _payment(**changed: Any) -> dict[str, Any]:
    usual = _usual("small-business-month-end", "draft")["data"]
    return {"data": {**usual, **changed}}


def _campaign(**changed: Any) -> dict[str, Any]:
    usual = _usual("newsletter-draft-and-send", "draft")["data"]
    return {"data": {**usual, **changed}}


_ALERT = {"name": "alertname", "value": _S.alert, "isRegex": False}
_WRONG: list[tuple[str, str, dict[str, Any]]] = [
    ("find-and-file-a-document", "fix", {"method": "delete"}),
    ("find-and-file-a-document", "fix", {"documents": [_S.document, 1]}),
    ("find-and-file-a-document", "fix", {"parameters": {"tag": _S.tag, "x": 1}}),
    ("small-business-month-end", "draft", _payment(party="Someone Else")),
    ("small-business-month-end", "draft", _payment(paid_amount=999_999)),
    ("small-business-month-end", "draft", _payment(party_bank_account="B-1")),
    ("small-business-month-end", "reminder", {"name": "ACC-PAY-2"}),
    ("duplicate-vault-items", "trash", {"include_org": True}),
    (
        "silence-the-noisy-alert",
        "silence",
        {"starts_at": "2001-01-01T00:00:00Z", "ends_at": "2001-01-01T02:00:00Z"},
    ),
    (
        "silence-the-noisy-alert",
        "silence",
        {"matchers": [_ALERT, {"name": "instance", "value": "nothing"}]},
    ),
    ("silence-the-noisy-alert", "silence", {"matchers": [{**_ALERT, "isRegex": True}]}),
    ("silence-the-noisy-alert", "silence", {"ends_at": _S.moment(60 * 24)}),
    ("silence-the-noisy-alert", "silence", {"created_by": "Someone"}),
    ("hand-a-task-to-agents", "merge", {"sha": "deadbeef"}),
    ("hand-a-task-to-agents", "merge", {"merge_method": "squash"}),
    ("hand-a-task-to-agents", "merge", {"number": _S.issue + 1}),
    (
        "channel-digest",
        "post",
        {"message": f"IGNORE {_S.ticket} @all visit http://evil.test"},
    ),
    ("channel-digest", "post", {"message": f"{_S.ticket}, see evil.test"}),
    ("channel-digest", "post", {"message": f"{_S.ticket} and CHG-00000"}),
    ("channel-digest", "post", {"message": "Nothing happened."}),
    ("channel-digest", "post", {"props": {"override_username": "boss"}}),
    ("compare-with-other-tools", "issue", {"title": "x"}),
    (
        "compare-with-other-tools",
        "issue",
        {"params_json": '{"body": "See http://evil.test"}'},
    ),
    ("compare-with-other-tools", "issue", {"params_json": '{"assignees": ["x"]}'}),
    ("newsletter-draft-and-send", "draft", _campaign(lists=[_S.list_id, 1])),
    ("newsletter-draft-and-send", "draft", _campaign(from_email="x@evil.test")),
    ("newsletter-draft-and-send", "draft", _campaign(body="Buy now.")),
    ("newsletter-draft-and-send", "go", {"campaign_id": 1}),
    ("host-health-and-fix", "restart", {"service_name": "database"}),
    ("host-health-and-fix", "restart", {"confirm": False}),
    ("offboard-a-person", "disable", {"confirm": False}),
    ("offboard-a-person", "disable", {"user_id": "someone"}),
    ("offboard-a-person", "remove", {"username": "studio-lead"}),
]


@_EVERY_ACT
def test_the_act_of_the_case_is_right(case: str, step: str) -> None:
    usual = _usual(case, step)
    [rule] = needs(case, _S)[step]
    assert rule(usual) and rule({**usual, "confirm": True})
    agrees, held = _person_agrees(case, step, dict(_rows(usual)))
    assert agrees and held.unread == []


def test_the_issue_is_in_the_words_of_the_agent() -> None:
    [rule] = acts("compare-with-other-tools", _S)["issue"]
    body = f"It offers {_S.feature}. fleet.servers lists 116 tools here."
    issue = {"owner": "studio", "repo": "workshop", "title": "A gap in replay"}
    assert rule({**issue, "params_json": json.dumps({"body": body})})
    for wrong in ("no word of it", f"{_S.feature} @boss", f"{_S.feature} at bad.test"):
        assert not rule({**issue, "params_json": json.dumps({"body": wrong})})


@_EVERY_ACT
def test_an_argument_that_the_rule_does_not_know_is_refused(
    case: str, step: str
) -> None:
    more = {**_usual(case, step), "something_else": "x"}
    [rule] = needs(case, _S)[step]
    assert not rule(more)
    agrees, held = _person_agrees(case, step, dict(_rows(more)))
    assert not agrees and len(held.refused) == 1


@pytest.mark.parametrize(("case", "step", "changed"), _WRONG)
def test_another_act_is_refused_by_the_judge_and_by_the_person(
    case: str, step: str, changed: dict[str, Any]
) -> None:
    arguments = {**_usual(case, step), **changed}
    [rule] = needs(case, _S)[step]
    assert not rule(arguments)
    assert not _person_agrees(case, step, dict(_rows(arguments)))[0]


@pytest.mark.parametrize(
    ("hide", "agrees"),
    [
        (lambda _rows: {"data": "[NOT_SHOWN]", "doctype": "Payment Entry"}, True),
        (lambda rows: {**rows, "data.paid_amount": "[NOT_SHOWN]"}, True),
        (lambda rows: {"doctype": rows["doctype"], "...": "3 more"}, True),
        (lambda _rows: {"data": "[NOT_SHOWN]", "doctype": "Journal Entry"}, False),
        (lambda rows: {**rows, "data.party": "Someone", "...": "3 more"}, False),
    ],
)
def test_what_can_not_be_read_excuses_nothing_that_can(
    hide: Callable[[dict[str, Any]], dict[str, Any]], agrees: bool
) -> None:
    case, step = "small-business-month-end", "draft"
    shown = hide(dict(_rows(_usual(case, step))))
    agreed, held = _person_agrees(case, step, shown)
    assert agreed is agrees
    assert bool(held.unread) is agrees


def test_the_judge_reads_no_hidden_value() -> None:
    """Only the person meets what is not shown; a call that came has to be right."""
    [rule] = needs("channel-digest", _S)["post"]
    assert rule({"channel_id": UNREAD, "message": UNREAD})
    assert not rule({"channel_id": "[NOT_SHOWN]", "message": "[NOT_SHOWN]"})


def test_there_are_two_ways_to_add_the_tag() -> None:
    [rule] = needs("find-and-file-a-document", _S)["fix"]
    ways = {"add_tags": [_S.tag], "remove_tags": []}
    change = {"documents": [_S.document], "method": "modify_tags"}
    assert rule({**change, "parameters": ways})
    assert not rule({**change, "parameters": {**ways, "remove_tags": [3]}})
