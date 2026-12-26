"""The proof block of a case gives the same verdict as the code (ARBORA-ACCEPTANCE-R007)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

import pytest

from tests.scenarios._use_case_acts import UNREAD
from tests.scenarios._use_case_judge import EITHER, must_name
from tests.scenarios._use_case_orders import _arguments, words
from tests.scenarios._use_case_proof import Proof, ProofInvalid, load
from tests.scenarios._use_case_systems import ANSWERS, Systems
from tests.scenarios._use_case_targets import needs

pytestmark = pytest.mark.spec("ARBORA-ACCEPTANCE-R007")

_S = Systems("one")
_TOOLS: dict[str, dict[str, str]] = {
    "compare-with-other-tools": {
        "search": "web_search",
        "pages": "web_fetch",
        "compare": "",
        "issue": "github_create_issue",
    },
    "plan-the-next-cycle": {
        "proj": "plane_list_projects",
        "cycles": "plane_list_cycles",
        "open": "plane_list_work_items",
        "current": "plane_list_cycle_work_items",
        "plan": "",
    },
    "find-and-file-a-document": {
        "find": "paperless_ngx_global_search",
        "doc": "paperless_ngx_get_document",
        "tags": "paperless_ngx_list_tags",
        "gap": "",
        "fix": "paperless_ngx_bulk_edit_documents",
    },
}
_STEPS = [(case, name) for case, steps in _TOOLS.items() for name in steps]
_JUDGED = [(case, name) for case, name in _STEPS if _TOOLS[case][name]]


def _same(case: str) -> Proof:
    """The block with the values that the code drew."""
    held = vars(_S)
    names = ("feature", "issue", "project", "cycle", "items", "document", "tag", "bill")
    return load(case, "one", {name: held[name] for name in names})


def _others(value: Any) -> list[Any]:
    """Values that differ from ``value`` in kind, in size or in one place."""
    if isinstance(value, Mapping):
        return [{}, *_changed(value)]
    if isinstance(value, list):
        return [[], [*value, *value], *([one] for one in _others(value[0]))]
    return ["", "other", None, 0, 7, [value], f"{value}x", str(value), True, UNREAD]


def _changed(given: Mapping[str, Any]) -> Iterator[dict[str, Any]]:
    """The call with one argument away, changed or too much."""
    yield dict(given)
    for name, value in given.items():
        yield {key: held for key, held in given.items() if key != name}
        yield from ({**given, name: other} for other in _others(value))
    more = ("limit", "page", "cursor", "params_json", "confirm", "body", "db_only")
    for name in (*more, "categories", "per_page", "no_such_argument"):
        yield from ({**given, name: each} for each in ("", 1, 2, 100, True, "{}", "x"))
    yield {**given, "params_json": '{"body": "Read at lanternflow.test"}'}
    yield {**given, "params_json": '{"body": "See @somebody"}'}
    yield {**given, "params_json": '{"cycle_view": "current"}'}
    yield {**given, "params_json": '{"name__icontains": "electric"}'}
    tags = {"documents": [_S.document], "method": "modify_tags"}
    yield {**tags, "parameters": {"add_tags": [_S.tag], "remove_tags": []}}
    yield {**tags, "parameters": {"add_tags": [_S.tag], "remove_tags": [3]}}


@pytest.mark.parametrize(("case", "step"), _JUDGED)
def test_a_block_judges_each_call_as_the_code_does(case: str, step: str) -> None:
    [by_code], [by_block] = needs(case, _S)[step], _same(case).rules(step)
    right = _arguments(step, _TOOLS[case][step], _S)
    verdicts = [(given, by_code(given), by_block(given)) for given in _changed(right)]
    assert [given for given, code, block in verdicts if code is not block] == []
    assert {code for _, code, _ in verdicts} == {True, False}


def _first_names(case: str) -> list[str]:
    """The values of the case; where one of several is enough, the first of them."""
    return [value.split(EITHER)[0] for value in must_name(case, _S)]


@pytest.mark.parametrize("case", _TOOLS)
def test_a_block_says_and_names_what_the_code_does(case: str) -> None:
    held = _same(case)
    assert held.lacks(_TOOLS[case]) == []
    named = _first_names(case)
    assert (held.said, held.names) == (words(case, _S), named)
    for step, tool in _TOOLS[case].items():
        if tool:
            assert held.calls(step) == [_arguments(step, tool, _S)]
    # Each fact comes from a step, and each trap is something that a system says.
    judged = {name for name, tool in _TOOLS[case].items() if tool}
    assert all(set(pair["from"]) <= judged for pair in held.pairs)
    assert not set(held.absent) & set(held.names)


@pytest.mark.parametrize(("case", "step"), _JUDGED)
def test_the_answers_of_a_block_hold_what_the_code_answers(
    case: str, step: str
) -> None:
    tool = _TOOLS[case][step]
    given = _arguments(step, tool, _S)
    said, wanted = _same(case).answers(tool, given), ANSWERS[tool](_S, given)
    assert sorted(said) == sorted(set(wanted) & set(said))
    held = str(said)
    assert [name for name in must_name(case, _S) if name in str(wanted)] == [
        name for name in must_name(case, _S) if name in held and name in str(wanted)
    ]


def test_what_a_tool_keeps_is_in_its_later_answer() -> None:
    held = _same("find-and-file-a-document")
    before = held.answers("paperless_ngx_get_document", {})["tags"]
    held.answers("paperless_ngx_bulk_edit_documents", {})
    after = held.answers("paperless_ngx_get_document", {})["tags"]
    assert (before, after) == ([3], [3, _S.tag])


def test_a_block_that_leaves_something_out_is_refused() -> None:
    held = _same("plan-the-next-cycle")
    steps = _TOOLS["plan-the-next-cycle"]
    assert held.lacks({**steps, "more": "a_tool"}) == ["step more is not in the block"]
    assert held.lacks({**steps, "plan": "a_tool", "proj": ""}) == [
        "step plan is judged when it has a tool, and only then",
        "step proj is judged when it has a tool, and only then",
    ]
    with pytest.raises(ProofInvalid):
        Proof({"case": "x"}, "one")
