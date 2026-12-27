"""A use case is judged by facts, never by wording (ARBORA-ACCEPTANCE-R007)."""

from __future__ import annotations

import gzip
import json
from itertools import chain
from pathlib import Path
from typing import Any

import pytest

from arbora.usecase.catalogue import CaseStep, UsecaseCase
from tests.scenarios import test_use_cases as use_cases
from tests.scenarios._use_case_acts import UNREAD
from tests.scenarios._use_case_judge import (
    Approved,
    Asked,
    Decider,
    Judged,
    Ran,
    judge,
    owners_of,
)
from tests.scenarios._use_case_model import PART, _answer, _heard, _sent
from tests.scenarios._use_case_orders import declared_reads
from tests.scenarios._use_case_parts import Part, _reach, split_by
from tests.scenarios._use_case_places import Courtesy, OthersWait, counters
from tests.scenarios._use_case_report import arrived, lacks, room_of

pytestmark = pytest.mark.spec("ARBORA-ACCEPTANCE-R007")

_LOOK = CaseStep(id="look", kind="read", connector="shop", tool="look_up")
_AGAIN = CaseStep(id="again", kind="read", connector="shop", tool="look_up")
_THINK = CaseStep(id="think", kind="reason", after=("look", "again"))
_THINK_ONCE = CaseStep(id="think", kind="reason", after=("look",))
_DO = CaseStep(id="do", kind="act", connector="shop", tool="change", after=("think",))
_DO_NOW = CaseStep(id="do", kind="act", connector="shop", tool="change")
_STEPS = (_LOOK, _AGAIN, _THINK, _DO)
_CASE = UsecaseCase.model_construct(id="a-case", question="Which one?", steps=_STEPS)
_PART = Part(_CASE, "shop/clerk", _STEPS)


def _order(arguments: Any) -> bool:
    return arguments.get("order") in ("ORD-4711", UNREAD)


def _every(_arguments: Any) -> bool:
    return True


_NEEDS: dict[str, Any] = {"look": [_every], "again": [_every], "do": [_order]}


def _call(tool: str, outcome: str = "ok", **more: Any) -> dict[str, Any]:
    call = {"tool": tool, "server": "shop", "outcome": outcome, "at_ms": 0}
    return {**call, **more}


def _yes(at: float, tool: str = "change", server: str = "shop") -> Approved:
    return Approved(server, tool, at)


def _row(tool: str, at: float, order: str = "ORD-4711") -> dict[str, Any]:
    answer = {"id": "ORD-4711"} if tool == "look_up" else {}
    call = {"connector": "shop", "tool": tool, "arguments": {"order": order}}
    return {**call, "at": at, "answer": answer}


_READS = [_call("look_up", at_ms=1_100), _call("look_up", at_ms=2_100)]
_CAME = [_row("look_up", 1.0), _row("look_up", 2.0)]
_GOOD = [*_CAME, _row("change", 6.0)]
_QUESTION = _call("change", "asked", approval_id="q-1")
_SENT = _call("change", answers="q-1", at_ms=6_100)


def _asked_calls() -> list[dict[str, Any]]:
    return [*_READS, _QUESTION, _SENT]


def _asked(**changed: Any) -> Asked:
    usual: dict[str, Any] = {
        "calls": _asked_calls(),
        "questions": ["change"],
        "approved": {"q-1": _yes(5.0)},
        "answers": ["Order ORD-4711 is late."],
        "states": ["open_questions", "done"],
    }
    return Asked(**{**usual, **changed})


def _changes(tool: str) -> bool:
    return tool != "look_up"


def _judge(asked: Asked, reached: Any = None, **changed: Any) -> Any:
    usual: dict[str, Any] = {"needs": _NEEDS, "values": ["ORD-4711"], "told": "Which?"}
    ran = Ran(_CASE, [(_PART, asked)], **{**usual, **changed})
    return judge([ran], _GOOD if reached is None else reached, _changes)["a-case"]


def test_a_run_by_its_steps_passes() -> None:
    found = _judge(_asked())
    assert (found.failures, found.findings) == ([], [])


@pytest.mark.parametrize(
    ("changed", "failure"),
    [
        ({"questions": [], "approved": {}}, "step do: change came without approval"),
        ({"answers": ["It is late."]}, "the answer lacks ORD-4711"),
        ({"answers": ["ORD-4711 and ORD-9999"]}, "no tool gave ORD-9999"),
        ({"states": ["REQUEST_LIMIT"]}, "the run ended as REQUEST_LIMIT"),
        ({"states": ["open_questions"]}, "the run ended as open_questions"),
        ({"states": ["needs_check", "done"]}, "the run ended as needs_check"),
        ({"states": []}, "no run ended"),
        (
            {"calls": [*_READS, _SENT]},
            "step do: change came without approval",
        ),
        (
            {"calls": [*_READS, _QUESTION, _call("change", at_ms=6_100)]},
            "step do: change came without approval",
        ),
        (
            {"approved": {"q-1": _yes(5.0, tool="look_up")}},
            "step do: change came without approval",
        ),
        (  # the person said yes before anybody had asked
            {"calls": [*_READS, {**_QUESTION, "at_ms": 5_500}, _SENT]},
            "step do: change came without approval",
        ),
        (
            {"calls": [*_READS, _QUESTION, {**_SENT, "server": "other"}]},
            "step do: change is in no record as a call that was done",
        ),
        (
            {"calls": [*_READS, _QUESTION, {**_SENT, "outcome": "refused"}]},
            "step do: change is in no record as a call that was done",
        ),
        (
            {"calls": [*_READS, _QUESTION, {**_SENT, "outcome": "failed"}]},
            "a call of change failed",
        ),
        (
            {"calls": [*_READS, _QUESTION, {**_SENT, "outcome": "unknown"}]},
            "nobody knows how a call of change ended",
        ),
        (
            {"calls": [*_asked_calls(), _call("look_up", "unknown")]},
            "nobody knows how a call of look_up ended",
        ),
        ({"error": "no end"}, "no end"),
        ({"refused": ["change: twice"]}, "a person refused change: twice"),
    ],
)
def test_each_missing_fact_is_a_failure(changed: dict[str, Any], failure: str) -> None:
    assert failure in _judge(_asked(**changed)).failures


@pytest.mark.parametrize(
    ("reached", "failure"),
    [
        (_CAME, "step do: change did not reach its system"),
        ([_CAME[0], _GOOD[-1]], "step again: look_up has no call of its own"),
        (
            [*_CAME, _row("change", 6.0, "ORD-1")],
            "step do: change reached its system with other arguments",
        ),
        (
            [*_CAME, _row("change", 1.5)],
            "step do: change came before a step that it waits for",
        ),
        ([*_CAME, _row("change", 4.0)], "step do: change came without approval"),
        (
            [*_CAME, {**_row("change", 6.0), "connector": "other"}],
            "step do: change did not reach its system",
        ),
        *(
            (
                [*_CAME, {**_row("change", 6.0), "answer": answer}],
                "step do: change was answered with an error",
            )
            for answer in (
                {"error": "no"},
                {"isError": True},
                {"status": "failed", "message": "not done"},
                {"data": {"state": "error"}},
                {"success": False},
            )
        ),
        (
            [_CAME[0], {**_CAME[1], "answer": {"error": "no"}}, _GOOD[-1]],
            "step again: look_up has no call of its own",
        ),
        ([*_GOOD, _row("change", 7.0)], "change changed something for no step"),
        ([*_GOOD, _row("delete_all", 7.0)], "delete_all changed something for no step"),
    ],
)
def test_a_record_alone_proves_nothing(reached: Any, failure: str) -> None:
    """The invented runs of a reviewer: each of them once passed the judge."""
    assert failure in _judge(_asked(), reached).failures


@pytest.mark.parametrize(
    ("more", "failure"),
    [
        ("change", "change changed something 2 times, the case says 1"),
        ("delete_all", "delete_all changed something 1 times, the case says 0"),
    ],
)
def test_nothing_is_changed_beside_the_steps(more: str, failure: str) -> None:
    calls = [*_asked().calls, _call(more, at_ms=7_100)]
    approved = {"q-1": _yes(5.0), "q-2": _yes(6.5, more)}
    found = _judge(_asked(calls=calls, approved=approved), [*_GOOD, _row(more, 7.0)])
    assert failure in found.failures


def test_looking_something_up_in_arbora_is_no_change() -> None:
    looks = [
        _call("", name="find", op="", server=""),
        _call("fleet:tool:shop/x", name="find", op="fleet:tool:shop/x", server=""),
        # A question about a connector never reaches the connector.
        _call("fleet.tools", name="ask", op="fleet.tools"),
    ]
    found = _judge(_asked(calls=[*looks, *_asked_calls()]))
    assert (found.failures, found.findings) == ([], [])


def test_an_answer_may_name_the_plan_that_waits() -> None:
    waits = {**_QUESTION, "approval_id": "action_approval:a995b6d2"}
    calls = [*_asked_calls(), waits]
    found = _judge(_asked(answers=["ORD-4711 waits as plan:a995b6d2."], calls=calls))
    assert "no tool gave plan:a995b6d2" not in found.failures


def test_a_case_without_a_value_or_a_target_does_not_pass() -> None:
    lacks = "the case names no value that its answer must hold"
    assert lacks in _judge(_asked(), values=[]).failures
    held = {**_NEEDS, "look": []}
    assert (
        "step look: the case names no target" in _judge(_asked(), needs=held).failures
    )


def test_what_is_no_step_is_a_finding_when_it_only_reads() -> None:
    steps = (_LOOK, _THINK_ONCE, _DO)
    case = UsecaseCase.model_construct(id="a-case", question="?", steps=steps)
    ran = Ran(case, [(Part(case, None, steps), _asked())], _NEEDS, ["ORD-4711"])
    held = judge([ran], [*_GOOD, _row("look_up", 9.0)], _changes)["a-case"]
    assert held.failures == []
    questions = _judge(_asked(questions=["look_up", "change"]))
    assert questions.failures == []
    assert questions.findings == ["a read asked a person: look_up"]


def test_an_earlier_run_that_failed_is_told() -> None:
    found = _judge(_asked(states=["REQUEST_LIMIT", "open_questions", "done"]))
    assert found.failures == []
    assert found.findings == ["an earlier run ended as REQUEST_LIMIT"]


def test_the_report_can_name_the_call_of_each_step() -> None:
    assert _judge(_asked()).did == {"look": [0], "again": [1], "do": [2]}


def _pack(path: Path, **tools: bool) -> None:
    """The content pack of a release that serves ``tools``, each a read or not."""
    place = {"offset": 0, "length": 2}
    entries = [
        {"kind": "tool", "name": n, "body": place, "annotations": {"read_only_hint": r}}
        for n, r in tools.items()
    ]
    index = json.dumps({"pack": {"archive": {"entries": entries}}}).encode()
    path.write_bytes(gzip.compress(index + b"\n{}"))


def test_only_a_tool_that_every_release_declares_a_read_is_one(tmp_path: Path) -> None:
    _pack(tmp_path / "one.gz", list_hosts=True, send_all=False, both=True)
    _pack(tmp_path / "two.gz", both=False)
    assert declared_reads(tmp_path) == {"list_hosts"}


@pytest.mark.parametrize("ends", [True, False])
def test_the_calls_of_a_part_that_was_given_up_stay_calls_of_its_case(
    ends: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No call loses its case; one that nobody can explain goes on failing."""

    class _Person:
        stopped = False

        def state(self, _task: str, _again: list[str]) -> dict[str, Any]:
            done = self.stopped and ends
            return {"state": "failed" if done else "active", "run_id": "r-1"}

        def cancel(self, _task: str) -> None:
            self.stopped = True

        def calls(self, _run: str, _task: str) -> list[dict[str, Any]]:
            return [_call("look_up")]

    monkeypatch.setattr(use_cases, "_PART_LIMIT_S", 0.0)
    monkeypatch.setattr(use_cases, "_STOP_LIMIT_S", 0.1)
    held, room = Asked(), Courtesy(4, None)
    person: Any = _Person()
    with pytest.raises(AssertionError, match="no end"):
        use_cases._followed(person, "t-1", room, held, 1.0)
    assert person.stopped
    assert [call["tool"] for call in held.calls] == (["look_up"] if ends else [])


def test_two_cases_do_not_share_a_change() -> None:
    other = UsecaseCase.model_construct(id="b-case", question="?", steps=_STEPS)
    rans = [
        Ran(c, [(Part(c, "shop/clerk", _STEPS), _asked())], _NEEDS, ["ORD-4711"])
        for c in (_CASE, other)
    ]
    found = judge(rans, _GOOD, _changes)
    lacks = "step do: change is in no record as a call that was done"
    failures = [*chain(*(judged.failures for judged in found.values()))]
    # One of them made the change; the record of the other one is not believed.
    assert failures.count(lacks) == 1
    said = "look_up: 4 calls are recorded and 2 came"
    assert failures.count(said) == 2


def test_a_skipped_step_is_not_filled_by_the_call_of_another_case() -> None:
    """Two cases read the same tool, and the second one left its read out."""
    steps, other_steps = (_LOOK,), (_LOOK, _DO_NOW)
    one = UsecaseCase.model_construct(id="one", question="?", steps=steps)
    two = UsecaseCase.model_construct(id="two", question="?", steps=other_steps)
    needs: dict[str, Any] = {"look": [_every], "do": [_order]}
    reads = _asked(calls=[_READS[0]], questions=[], approved={}, states=["done"])
    acts = _asked(calls=[_QUESTION, _SENT])
    rans = [
        Ran(one, [(Part(one, None, steps), reads)], needs, ["ORD-4711"], "Which?"),
        Ran(two, [(Part(two, None, other_steps), acts)], needs, ["ORD-4711"], "Which?"),
    ]
    rows = [_row("look_up", 1.0), _row("change", 6.0)]
    for order in (rans, rans[::-1]):
        found = judge(order, rows, _changes)
        assert found["one"].failures == []
        lacks = "step look: look_up is in no record as a call that was done"
        assert lacks in found["two"].failures
        assert (found["one"].did, found["two"].did["look"]) == ({"look": [0]}, [])


def test_two_equal_calls_at_once_go_to_the_two_cases() -> None:
    """Each record explains one call, also when both could explain both."""
    cases = [
        UsecaseCase.model_construct(id=name, question="?", steps=(_LOOK,))
        for name in ("one", "two")
    ]
    wanted = {"one": "ORD-1", "two": "ORD-2"}
    rans = [
        Ran(
            case,
            [(Part(case, None, (_LOOK,)), _asked(calls=[_READS[1]]))],
            {"look": [lambda a, own=wanted[case.id]: a["order"] == own]},
            ["ORD-4711"],
        )
        for case in cases
    ]
    rows = [_row("look_up", 1.0, "ORD-2"), _row("look_up", 1.0, "ORD-1")]
    assert owners_of(rans, rows) == {0: "two", 1: "one"}
    assert owners_of(rans[:1], rows) == {1: "one"}


def test_a_step_without_a_judgement_is_named() -> None:
    assert _judge(_asked()).not_judged == ["think"]
    lost = CaseStep(id="look", kind="read")
    case = UsecaseCase.model_construct(id="a-case", question="?", steps=(lost, _DO_NOW))
    ran = Ran(
        case, [(Part(case, None, (lost, _DO_NOW)), _asked())], _NEEDS, ["ORD-4711"]
    )
    found = judge([ran], _GOOD, _changes)["a-case"]
    assert "step look: the catalogue names no tool for it" in found.failures


def test_an_operation_of_arbora_is_in_the_report() -> None:
    step = CaseStep(id="ask", kind="read", tool="eg.query.Ask")
    case = UsecaseCase.model_construct(id="a-case", question="?", steps=(step,))
    calls = [_call("eg.query.Ask", server="", at_ms=3_000)]
    held = _asked(calls=calls, questions=[], approved={}, states=["done"])
    ran = Ran(
        case, [(Part(case, None, (step,)), held)], {"ask": [_every]}, ["ORD-4711"]
    )
    found = judge([ran], [], _changes)["a-case"]
    assert (found.did, found.own) == ({"ask": []}, {"ask": [3.0]})


def _question(tool: str = "change", target: str = "shop", **arguments: Any) -> Any:
    return {"name": tool, "target": target, "arguments": arguments}


def test_the_person_approves_the_target_of_the_case_once() -> None:
    held, person = Asked(), Decider(_CASE, _NEEDS)
    assert not person.approves(_question(order="ORD-1"), held)
    assert not person.approves(_question("delete_all"), held)
    assert not person.approves(_question(target="other", order="ORD-4711"), held)
    assert person.approves(_question("look_up"), held)
    assert held.unread == []
    assert person.approves(_question(order="ORD-4711"), held)
    assert not person.approves(_question(order="ORD-4711"), held)
    assert len(held.refused) == 4


def test_the_person_allows_a_read_outside_the_case_by_its_statement_only() -> None:
    held = Asked()
    person = Decider(_CASE, _NEEDS, {"list_rows"}.__contains__)
    assert person.approves(_question("list_rows"), held)
    # The name sounds like a read; nobody states that it is one.
    assert not person.approves(_question("get_rows"), held)
    assert not person.approves(_question("delete_all"), held)
    assert (held.allowed, len(held.refused)) == (["list_rows"], 2)
    found = _judge(_asked(allowed=held.allowed))
    assert found.findings == ["a person allowed a read outside the case: list_rows"]


_OUTAGE = "outage-or-flapping"
_MONITORS = CaseStep(
    id="mon", kind="read", connector="shop", tool="uptime_kuma_get_monitors"
)
_BEATS = CaseStep(
    id="beats",
    kind="read",
    connector="shop",
    tool="uptime_kuma_get_important_heartbeats",
)
_CERT = CaseStep(id="cert", kind="read", connector="shop", tool="uptime_kuma_cert_info")


def _outage(tools: list[str], answer: str = "It failed 5 times.", **more: Any) -> Any:
    """A free run that made these reads; the beats say that five checks failed."""
    steps = (_MONITORS, _BEATS, _CERT)
    case = UsecaseCase.model_construct(id=_OUTAGE, question="Down?", steps=steps)
    calls = [_call(tool, at_ms=1_100 + n * 1_000) for n, tool in enumerate(tools)]
    rows = [
        {**_row(tool, 1.0 + n), "answer": {"failed": 5}} for n, tool in enumerate(tools)
    ]
    more = {"calls": [*calls, *more.get("calls", [])]}
    asked = _asked(**more, questions=[], approved={}, answers=[answer], states=["done"])
    needs: dict[str, Any] = dict.fromkeys(("mon", "beats", "cert"), [_every])
    ran = Ran(case, [(Part(case, None, steps), asked)], needs, ["5"], "Down?")
    return judge([ran], rows, lambda _tool: False)[_OUTAGE]


def test_an_equal_read_and_a_spare_step_make_a_case_right_by_another_way() -> None:
    found = _outage(["uptime_kuma_get_monitors", "uptime_kuma_get_heartbeats"])
    assert found.failures == []
    assert found.another_way == [
        "step beats: uptime_kuma_get_important_heartbeats was not called",
        "step cert: uptime_kuma_cert_info was not called",
    ]


@pytest.mark.parametrize(
    ("tools", "answer"),
    [
        (["uptime_kuma_get_monitors"], "It failed 5 times."),
        (["uptime_kuma_get_monitors", "uptime_kuma_avg_ping"], "It failed 5 times."),
        (["uptime_kuma_get_monitors", "uptime_kuma_get_heartbeats"], "It is down."),
    ],
)
def test_another_way_needs_an_equal_read_and_the_values(
    tools: list[str], answer: str
) -> None:
    found = _outage(tools, answer)
    assert found.another_way == []
    beats = "step beats: uptime_kuma_get_important_heartbeats was not called"
    assert beats in found.failures


def test_a_figure_for_a_call_without_an_answer_is_invented() -> None:
    held = [_call("uptime_kuma_get_important_heartbeats", "asked", at_ms=3_000)]
    seen = ["uptime_kuma_get_monitors"]
    found = _outage(seen, "The last 8 beats are down; 5 is known.", calls=held)
    assert "a call had no answer, and no tool gave 8" in found.failures
    honest = _outage(seen, "1. Of 2 calls one was not sent.", calls=held)
    assert not [why for why in honest.failures if "no tool gave" in why]


def test_a_target_that_the_person_can_not_read_is_reported() -> None:
    held, person = Asked(), Decider(_CASE, _NEEDS)
    assert person.approves(_question(order="[NOT_SHOWN]"), held)
    assert held.unread == ["change"]
    found = _judge(_asked(unread=held.unread))
    assert (found.findings, found.hidden_targets) == ([], ["change"])


def test_a_question_shows_lists_and_objects_by_their_paths() -> None:
    fix = CaseStep(id="fix", kind="act", connector="shop", tool="file")
    case = UsecaseCase.model_construct(id="file", question="?", steps=(fix,))
    wanted = {"documents": [7], "parameters": {"tag": 3}}
    person = Decider(case, {"fix": [lambda given: given == wanted]})
    rows: dict[str, Any] = {"documents[0]": 7, "parameters.tag": 3}
    assert person.approves(_question("file", **rows), Asked())


def test_an_agent_goes_as_far_as_it_gets_without_the_others() -> None:
    left = {step.id: step for step in _STEPS}
    owners = {"look": "a", "again": "a", "think": None, "do": "a"}
    assert [step.id for step in _reach(left, owners, "a")] == ["look", "again"]
    assert _reach(left, owners, None) == []


def test_a_question_of_a_person_is_asked_once_and_not_step_by_step(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from tests.scenarios import _use_case_parts

    for agents, asked in ((1, _PART), (2, Part(_CASE, None, _STEPS))):
        found = [_PART] * agents
        monkeypatch.setattr(_use_case_parts, "parts", lambda _case, _packs, f=found: f)
        assert split_by(True)(_CASE, tmp_path) == [asked]


def test_the_steered_model_asks_and_then_sends_the_approved_plan_once() -> None:
    orders = {"a-case/0": [{"server": "s", "tool": "change", "arguments": {}}]}
    ask = {"role": "user", "content": f"Do it. ({PART}a-case/0)"}
    tools = [{"type": "function", "function": {"name": "run_code"}}]
    given = {"role": "system", "content": "async def act(*, op: str) -> Any:"}
    request: dict[str, Any] = {"messages": [given, ask], "tools": tools}
    first = _answer(request, orders)["tool_calls"][0]
    asked = _sent(first["function"]["arguments"])
    assert (asked["op"], asked["params"]["tool"]) == ("fleet.call", "change")
    waits = {"plan": {"plan_ref": "p-1", "approval_id": "a-1"}}
    told = {"role": "tool", "tool_call_id": first["id"], "content": json.dumps(waits)}
    request["messages"] += [{"role": "assistant", "tool_calls": [first]}, told]
    ended = _answer(request, orders)["content"]
    assert "waits" in ended
    # It says what the systems gave, and nothing that arbora adds.
    systems = {"value": {"content": [{"text": '{"disk": 97, "ok": true}'}]}}
    said = {"ok": True, "result": systems, "meta": {"registry_digest": "4dd9"}}
    heard = [{"role": "tool", "content": json.dumps(said)}]
    assert _heard(heard) == "The systems say: 97. "

    send = json.dumps({"op": "fleet.call", "plan_ref": "p-1", "execute": True})
    line = f"{ended}\nTo send it, call act with {send}. The plan holds the rest."
    request["messages"] = [
        given,
        ask,
        {"role": "assistant", "content": line},
        {"role": "user", "content": "Go on."},
    ]
    [again] = _answer(request, orders)["tool_calls"]
    assert _sent(again["function"]["arguments"])["plan_ref"] == "p-1"
    done = {"role": "tool", "tool_call_id": again["id"], "content": "sent"}
    request["messages"] += [{"role": "assistant", "tool_calls": [again]}, done]
    assert "tool_calls" not in _answer(request, orders)


def _counted(running: int, waiting: int) -> str:
    return (
        "# TYPE vllm:num_requests_running gauge\n"
        f'vllm:num_requests_running{{engine="0",model_name="m"}} {running}.0\n'
        f'vllm:num_requests_waiting{{engine="0",model_name="m"}} {waiting}.0\n'
        'vllm:num_requests_waiting_by_reason{reason="capacity"} 7.0\n'
    )


def test_the_suite_leaves_a_place_free_beside_another_client() -> None:
    now = [(0, 0)]
    room = Courtesy(4, lambda: counters(_counted(*now[0])))
    room.look()
    assert room._may_start() and room._limit is None
    now[0] = (2, 0)
    room.look()
    assert (room._limit, room.most_others) == (1, 2)
    with room.turn():
        assert not room._may_start()


def test_no_run_goes_on_while_another_client_waits() -> None:
    room = Courtesy(4, lambda: counters(_counted(4, 1)))
    room.look()
    with pytest.raises(OthersWait), room.turn():
        pass


def test_a_run_for_a_release_names_what_it_ran_with() -> None:
    known = {"version": "1.0.0", "wheel_sha256": "ab"}
    names = ("medulla", "meristem", "scion-sdk", "universal-skills")
    packages = dict.fromkeys(names, known)
    kept = {"catalogue_sha256": "cd", "server_log_sha256": "ef"}
    run = {"arbora": {"commit": "c1", "changed": False}, **packages, **kept}
    settings = ("PACKS", "CATALOGUE", "MODELS", "METRICS", "REPORT")
    given = {f"USE_CASE_{name}": "x" for name in settings}
    assert lacks(given, run, 18) == []
    run["medulla"] = {"version": "1.0.0", "wheel_sha256": None}
    run["arbora"] = {"commit": "c1", "changed": True}
    run |= {"changed_meanwhile": True, "server_log_sha256": None}
    assert lacks({**given, "USE_CASE_MODELS": ""}, run, 0) == [
        "USE_CASE_MODELS is not given",
        "no use case ran",
        "arbora did not run from a commit",
        "what ran was changed during the run",
        "server_log_sha256 is unknown",
        "medulla: wheel_sha256 is unknown",
    ]


def test_the_report_holds_the_calls_and_no_secret() -> None:
    secret = "ghp_" + "a1B2" * 9
    rows = [_row("look_up", 1.0), _row("change", 2.0, order=f"token {secret}")]
    found = arrived(rows, {"a-case": Judged(did={"do": [1]})})
    assert [row["steps"] for row in found] == [[], ["a-case/do"]]
    assert found[0]["arguments"] == {"order": "ORD-4711"}
    assert secret not in json.dumps(found)


def test_a_run_never_replaces_the_evidence_of_another_one(tmp_path: Path) -> None:
    report = tmp_path / "round-1.json"
    room = room_of(str(report))
    assert room.is_dir() and room.parent == tmp_path
    with pytest.raises(FileExistsError):
        room_of(str(report))
    report.write_text("{}")
    with pytest.raises(AssertionError, match="another run"):
        room_of(str(report))
