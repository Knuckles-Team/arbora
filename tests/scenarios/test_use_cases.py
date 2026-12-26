"""Every use case of the catalogue through the real way (ARBORA-ACCEPTANCE-R007).

A person starts the agent that the case names from its template, at the door of a served
arbora with a real engine. The released connectors are served from their packs, before
invented systems. The cases run at the same time, so the places of the model are shared.

``USE_CASE_PACKS`` names the directory of the packs, and ``USE_CASE_CATALOGUE`` the
catalogue. The model is a steered one, which proves the way. ``USE_CASE_MODELS`` holds a
``CHAT_MODELS`` value instead, for the model of an installation. ``USE_CASE_ROUNDS`` runs
every case so many times. ``USE_CASE_METRICS`` is the address of the counters of that
model's server. ``USE_CASE_REPORT`` is the file for the measured values. The calls and
the logs of the run stay in the folder beside it, and an earlier report is never replaced.
``USE_CASE_RELEASE=1`` marks the run for a release: then nothing is skipped, and the
versions of everything that ran have to be known.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest

from arbora.api.ops.registry_factory import get_registry
from arbora.security.role_rights import PERSON, role_rights
from arbora.security.scope_registry import scope_classes
from arbora.usecase.catalogue import UsecaseCase
from tests import test_real_boot as real_boot
from tests.access.test_approval_decision_real_engine import (
    AGENT,
    COLLEAGUE,
    OWNER,
    TENANT_GRAPH,
    Runtime,
    _prepare,
    enter_people,
)
from tests.scenarios import _use_case_sources as sources
from tests.scenarios._use_case_again import judged_again, keep
from tests.scenarios._use_case_beside import Beside, small_request
from tests.scenarios._use_case_fleet import CapturedFleet, server_of
from tests.scenarios._use_case_judge import (
    Approved,
    Asked,
    Decider,
    Judged,
    Ran,
    judge,
    must_name,
    owners_of,
)
from tests.scenarios._use_case_model import MODEL, PART
from tests.scenarios._use_case_named import bundled, inputs_of, own_questions
from tests.scenarios._use_case_orders import (
    catalogue,
    changes_something,
    is_read,
    ordered,
    words,
)
from tests.scenarios._use_case_parts import Part, split_by
from tests.scenarios._use_case_places import Courtesy, OthersWait, counters
from tests.scenarios._use_case_report import (
    JUDGED_BY,
    arrived,
    at_the_end,
    digests,
    file_digest,
    hidden_targets,
    lacks,
    overview,
    ran_with,
    room_of,
)
from tests.scenarios._use_case_systems import Systems
from tests.scenarios._use_case_targets import needs
from tests.test_real_boot_governance import PERSON_ROLES, Door

#: A run that stands for a release: whatever is missing then is a failure, no skip.
_RELEASE = os.environ.get("USE_CASE_RELEASE") == "1"
pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.spec("ARBORA-ACCEPTANCE-R007"),
    pytest.mark.skipif(
        not _RELEASE
        and not {"USE_CASE_PACKS", "USE_CASE_CATALOGUE"} <= os.environ.keys(),
        reason="no use case ran: USE_CASE_PACKS and USE_CASE_CATALOGUE are not given",
    ),
]

_PACKS = Path(os.environ.get("USE_CASE_PACKS", "."))
_ROUNDS = int(os.environ.get("USE_CASE_ROUNDS", "1"))
#: ``1`` asks each case once and in the words of a person, without the steps of the case.
_BARE = os.environ.get("USE_CASE_BARE") == "1"
#: ``1`` starts each case by its name, so that its agents do its steps.
_NAMED = os.environ.get("USE_CASE_BY_NAME") == "1"
#: ``1`` starts each case by its question alone; the engine has to find its workflow.
_FOUND = os.environ.get("USE_CASE_BY_QUESTION") == "1"
#: Whether each case has to run as the graph of its agents.
_LED = _NAMED or _FOUND
_WHOLE = _BARE or _LED
_split = split_by(_WHOLE)
#: Whether the model of an installation answers, and not the steered one.
_FREE = bool(os.environ.get("USE_CASE_MODELS"))
_SERVER_LOG = "servers.log"
_ENDED = {"done", "open_questions", "needs_check", "failed"}
_PART_LIMIT_S = 1500.0
#: How many agents work at the same time in a round: the places of the steered model.
PLACES = 12
#: How long a run that the suite stopped may need to end.
_STOP_LIMIT_S = 60.0
#: The first test waits for the start and for all rounds; a part has its own limit.
pytestmark.append(pytest.mark.timeout(1800 + 4 * _PART_LIMIT_S * _ROUNDS))


#: What arbora gives everybody who signs in, and what the test needs to write its data.
_RIGHTS = {*COLLEAGUE, *role_rights(list(get_registry()), scope_classes())[PERSON]}
#: The directory entry of the person who asks; the one who decides is the first entry.
_ASKS = "usr:person-1"
_CASES = catalogue()
#: The case that runs once more with a connector that refuses one of its reads.
_REFUSED_CASE = "outage-or-flapping"
_REFUSES = "uptime_kuma_get_important_heartbeats"
_EVERY_CASE = pytest.mark.parametrize("case", _CASES, ids=[case.id for case in _CASES])


def _told_state(read: httpx.Response, again: list[str]) -> dict[str, Any] | None:
    """The state in the answer; a refusal that asks to try again is noted instead."""
    if read.status_code == 200:
        return dict(read.json()["result"]["value"])
    refusal = read.json()["error"]
    assert refusal["retryable"] is True, f"{read.url}: {read.text[:1500]}"
    again.append(refusal["code"])
    return None


class _Person:
    """One person who asks, and another one who answers the questions of arbora."""

    def __init__(self, stack: dict[str, Any], issuer: Any) -> None:
        def door(name: str) -> _Rpc:
            roles = tuple(sorted({*PERSON_ROLES, *_RIGHTS}))
            return _Rpc(stack, lambda: issuer.token(name, roles=roles))

        self.asks, self.decides, self._stack = door(AGENT), door(OWNER), stack

    def _keyed(self, door: Door, op_id: str, params: dict[str, Any]) -> Any:
        """A call of a person; a preview that arbora shows first is accepted as it is."""
        headers = {"Idempotency-Key": uuid.uuid4().hex}
        answer = door.post(op_id, params, **headers)
        if answer.status_code == 428:
            plan = answer.json()["error"]["details"].get("plan_ref")
            assert plan, f"{op_id} shows no plan: {answer.text[:1500]}"
            headers["Arbora-Plan-Ref"] = plan
            answer = door.post(op_id, {**params, "require_plan": True}, **headers)
        assert answer.status_code == 200, f"{op_id}: {answer.text[:1500]}"
        return answer.json()["result"]

    def start(self, part: Part, text: str, context: str | None) -> dict[str, Any]:
        message: dict[str, Any] = {
            "kind": "message",
            "role": "user",
            "parts": [{"kind": "text", "text": text}],
            "messageId": uuid.uuid4().hex,
            "metadata": {},
        }
        if context:
            message["contextId"] = context
        params: dict[str, Any] = {"message": message, "blocking": False}
        if part.template:
            params["template"] = part.template
        return dict(self._keyed(self.asks, "agents.run", params)["value"])

    def start_named(self, case: UsecaseCase, text: str, own: str) -> dict[str, Any]:
        """Start the case by its name; the person says what its inputs ask for."""
        message = {
            "kind": "message",
            "role": "user",
            "parts": [{"kind": "text", "text": text}],
            "messageId": uuid.uuid4().hex,
            "metadata": {},
        }
        asked = {"id": f"usecase/{case.id}", "inputs": inputs_of(case, own)}
        params = {"message": message, "blocking": False, "workflow": asked}
        return dict(self._keyed(self.asks, "agents.run", params)["value"])

    def start_led(self, part: Part, text: str, own: str) -> dict[str, Any]:
        """Start the graph of a case: by its question alone, or by its name."""
        if _FOUND:
            return self.start(part, text, None)
        return self.start_named(part.case, text, own)

    def child(self, run: str) -> dict[str, Any] | None:
        """The record of the run of one step; ``None`` when the step never started."""
        read = self.asks.post("agents.tasks.get", {"task_id": run})
        return None if read.status_code == 404 else _told_state(read, [])

    def waiting(self) -> list[dict[str, Any]]:
        """The open questions, as the person who decides sees them."""
        read = self.decides.answer("approvals.list", {"state": "pending", "limit": 100})
        return list(read["items"])

    def state(self, task: str, again: list[str]) -> dict[str, Any] | None:
        """The state of a run, or ``None`` when arbora says that it has to wait."""
        read = self.asks.post("agents.tasks.get", {"task_id": task})
        return _told_state(read, again)

    def cancel(self, task: str) -> None:
        self._keyed(self.asks, "agents.tasks.cancel", {"task_id": task})

    def calls(self, run: str, task: str) -> list[dict[str, Any]]:
        """The calls of the run, each by its tool or by the operation of arbora."""
        wanted = {"run_id": run, "task_id": task, "limit": 1000}
        read = self.asks.answer("runs.calls", wanted)
        assert not read["has_more"], "a run made more calls than the suite reads"
        return [
            {**c, "ok": c["outcome"] == "ok", "tool": c["tool"] or c["op"]}
            for c in read["calls"]
        ]

    def answer_of(self, task: str) -> str:
        body = {"jsonrpc": "2.0", "id": "1", "method": "tasks/get"}
        read = self.asks.rpc({**body, "params": {"id": task}})
        artifacts = (read.get("result") or {}).get("artifacts") or []
        held = [p.get("text", "") for a in artifacts for p in a.get("parts", [])]
        return "\n".join(held)

    def shown(self, approval: str) -> dict[str, Any]:
        """The question as the person who decides reads it."""
        read = self.decides.answer("approvals.get", {"approval_id": approval})
        return dict(read["item"])

    def approve(self, approval: str) -> None:
        self._decide(approval, "approved")

    def refuse(self, approval: str) -> None:
        self._decide(approval, "denied")

    def _decide(self, approval: str, word: str) -> None:
        wanted, item = {"approval_id": approval}, self.shown(approval)
        decision = {"decision": word, "reason": "the case says so"}
        decision["plan_digest"] = item["plan_digest"]
        self._keyed(self.decides, "approvals.decide", {**wanted, **decision})


class _Rpc(Door):
    """The door with the A2A way beside it."""

    def rpc(self, body: dict[str, Any]) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._token()}"}
        url = f"{self._stack['base_url']}/a2a"
        return dict(httpx.post(url, json=body, headers=headers, timeout=120).json())


def _is_over(state: Mapping[str, Any] | None) -> bool:
    return state is not None and state["state"] in _ENDED


def _ended(
    person: _Person, task: str, room: Courtesy, again: list[str]
) -> dict[str, Any]:
    ends = time.monotonic() + _PART_LIMIT_S
    state = person.state(task, again)
    while not _is_over(state):
        assert time.monotonic() < ends, f"no end: {state}"
        room.require()
        time.sleep(0.5)
        state = person.state(task, again)
    return dict(state or {})


def _answer(person: _Person, approval: str, decider: Decider, held: Asked) -> None:
    """Decide about one question that a run left open."""
    item = person.shown(approval)
    if item["state"] != "pending":
        return
    tool = item["call"]["name"]
    held.questions.append(tool)
    if not decider.approves(item["call"], held):
        person.refuse(approval)
        return
    yes = Approved(item["call"]["target"], tool, time.time())
    person.approve(approval)
    held.approved[approval] = yes


def _since(began: float, calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The recorded calls of a run, with the time at which it began."""
    return [{**call, "since": began} for call in calls]


def _stopped(person: _Person, task: str, again: list[str]) -> dict[str, Any] | None:
    """The state of a run that the suite gave up and stopped; ``None`` if it goes on."""
    person.cancel(task)
    ends = time.monotonic() + _STOP_LIMIT_S
    while time.monotonic() < ends:
        state = person.state(task, again)
        if _is_over(state):
            return state
        time.sleep(0.5)
    return None


def _followed(
    person: _Person, task: str, room: Courtesy, held: Asked, began: float
) -> dict[str, Any]:
    """The run to its end. Its calls stay calls of this case, also when it is given up."""
    try:
        state = _ended(person, task, room, held.again)
    except (AssertionError, OthersWait):
        stopped = _stopped(person, task, held.again)
        if stopped is not None:
            held.calls += _since(began, person.calls(stopped["run_id"], task))
        raise
    held.calls += _since(began, person.calls(state["run_id"], task))
    return state


def _turn(
    person: _Person,
    part: Part,
    text: str,
    held: Asked,
    context: Any,
    room: Courtesy,
    decider: Decider,
) -> Any:
    """One run to its end; the questions that it left open are answered afterwards."""
    began = time.time()
    with room.turn():
        task = person.start(part, text, context)
        held.tasks.append(task["id"])
        held.began.append(began)
        state = _followed(person, task["id"], room, held, began)
    assert (state["template"] or {}).get("template_id") == part.template, state
    failed = state["state"] == "failed"
    held.states.append(state["error_code"] if failed else state["state"])
    held.answers.append(person.answer_of(task["id"]))
    waiting = [each["approval_id"] for each in state["open_questions"]]
    for approval in waiting:
        _answer(person, approval, decider, held)
    return task.get("contextId"), bool(waiting)


def _led_turn(
    person: _Person, part: Part, text: str, held: Asked, room: Courtesy, way: _Way
) -> None:
    """The graph of a case, to its end; its agents wait for the answers."""
    began = time.time()
    with room.turn():
        task = person.start_led(part, text, way.own)
        held.tasks.append(task["id"])
        held.began.append(began)
        first = _first_state(person, task["id"], held.again)
        held.choice = first["choice"]
        steps = _led_steps(first)
        runs = [step["run_id"] for step in steps]
        state = _answered_until_its_end(person, task["id"], runs, room, held, way)
    failed = state["state"] == "failed"
    held.states.append(state["error_code"] if failed else state["state"])
    held.answers.append(person.answer_of(task["id"]))
    held.lead_calls = len(person.calls(state["run_id"], task["id"]))
    held.agents = []
    for step in steps:
        child = person.child(step["run_id"])
        if child is None:
            continue
        row = {"step": step["step_id"], "agent": child["agent_id"]}
        row["state"] = child["state"]
        row["parent_step"] = (child["parent"] or {}).get("task_id")
        held.agents.append(row)
        held.calls += _since(began, person.calls(step["run_id"], step["run_id"]))


def _led_steps(state: dict[str, Any]) -> list[dict[str, Any]]:
    """The steps that agents do; none when the question got no graph."""
    graph = state["graph"] or {"steps": []}
    return [step for step in graph["steps"] if step["run_id"]]


def _first_state(person: _Person, task: str, again: list[str]) -> dict[str, Any]:
    ends = time.monotonic() + _STOP_LIMIT_S
    while (state := person.state(task, again)) is None:
        assert time.monotonic() < ends, "the run can not be read"
        time.sleep(0.5)
    return state


def _answered_until_its_end(
    person: _Person,
    task: str,
    runs: list[str],
    room: Courtesy,
    held: Asked,
    way: _Way,
) -> dict[str, Any]:
    ends = time.monotonic() + _PART_LIMIT_S
    while not _is_over(state := person.state(task, held.again)):
        assert time.monotonic() < ends, f"no end: {state}"
        room.require()
        for approval in own_questions(person.waiting(), runs):
            _answer(person, approval, way.decider, held)
        time.sleep(1)
    return dict(state or {})


@dataclass(frozen=True, slots=True)
class _Way:
    """What the person says for the inputs of a case, and how they decide."""

    own: str
    decider: Decider


def _work_named(
    person: _Person, part: Part, text: str, room: Courtesy, way: _Way
) -> Asked:
    held, began = Asked(agents=[]), time.monotonic()
    try:
        _led_turn(person, part, text, held, room, way)
    except (AssertionError, OthersWait) as failed:
        held.error = str(failed)[:1500]
    held.seconds = round(time.monotonic() - began, 1)
    return held


def _work(
    person: _Person,
    part: Part,
    text: str,
    context: Any,
    room: Courtesy,
    decider: Decider,
) -> tuple[Asked, Any]:
    held, began = Asked(), time.monotonic()
    try:
        # The question, and an answer for each call: a step can need more than one.
        for _ in range(2 + 2 * len(part.tools)):
            context, waits = _turn(person, part, text, held, context, room, decider)
            if not waits:
                break
            text = "I decided what you asked for. Please go on."
    except (AssertionError, OthersWait) as failed:
        held.error = str(failed)[:1500]
    held.seconds = round(time.monotonic() - began, 1)
    return held, context


def _its_steps(part: Part, before: list[str]) -> str:
    """What this part is about, when the case is asked in parts."""
    if _WHOLE or (part.template is not None and not before):
        return ""
    return f"Your part now: {'; '.join(step.label for step in part.steps)}."


def _mark(case: UsecaseCase) -> str:
    """How the steered model knows the case; a question must not tell its name."""
    return f"c{_CASES.index(case)}" if _FOUND else case.id


def _marked(orders: dict[str, Any]) -> dict[str, Any]:
    """The orders of the steered model under the marks of the cases."""
    marks = {case.id: _mark(case) for case in _CASES}
    split = ((*key.partition("/"), calls) for key, calls in orders.items())
    return {f"{marks[case]}/{rest}": calls for case, _, rest, calls in split}


def _spoken(part: Part, own: str, number: int, before: list[str]) -> str:
    """What the person says: the question, their own words and what is known by now."""
    case = part.case
    said = [case.question, own, _its_steps(part, before)]
    if before:
        said.append("What is known by now:\n" + "\n".join(before))
    said.append(f"({PART}{_mark(case)}/{number})")
    return "\n\n".join(filter(None, said))


class _Round:
    """The cases once, at the same time, on one set of values."""

    def __init__(
        self,
        person: _Person,
        fleet: CapturedFleet,
        systems: Systems,
        room: Courtesy,
        cases: list[UsecaseCase] = _CASES,
        name: str = "refused",
    ) -> None:
        self._person, self._fleet, self._systems = person, fleet, systems
        self._room, self._cases, self._began = room, cases, time.time()
        self.judged: dict[str, Judged] = {}
        self.reached: list[dict[str, Any]] = []
        self.rans: list[Ran] = []
        self._name, self._kept = name, dict[str, Any]()

    def run(self, room: Path) -> None:
        """All cases once; what they worked with stays in a folder of this round."""
        self._kept = keep(room, self._name)
        with ThreadPoolExecutor(max(1, len(self._cases))) as pool:
            self.rans = list(pool.map(self._case, self._cases))
        self.reached = self._came()
        self.judged = judge(self.rans, self.reached, changes_something)

    @property
    def told(self) -> dict[str, Any]:
        """This round in the report."""
        return {
            **self._kept,
            "began": self._began,
            "question_only": _WHOLE,
            "by_name": _NAMED,
            "by_question": _FOUND,
            "effect_marks": os.environ.get("USE_CASE_MARKS", "of the packs"),
            # With the seed and the time, anybody can make the values again.
            "seed": self._systems.seed,
            "drawn_at": self._systems.now.isoformat(),
            "cases": [overview(ran, self.judged) for ran in self.rans],
            "hidden_targets": hidden_targets(self.judged),
            "arrived": arrived(
                self.reached, self.judged, owners_of(self.rans, self.reached)
            ),
            "runs": self.measured,
            "told": self.said,
        }

    @property
    def measured(self) -> dict[str, Any]:
        """What was measured in each part of each case."""
        return {r.case.id: [asdict(held) for _, held in r.done] for r in self.rans}

    @property
    def said(self) -> dict[str, str]:
        """What the person said in each case."""
        return {ran.case.id: ran.told for ran in self.rans}

    def _came(self) -> list[dict[str, Any]]:
        """The calls of this round that came to the systems."""
        return [call for call in self._fleet.calls() if call["at"] >= self._began]

    def _work(
        self, part: Part, text: str, context: Any, way: _Way
    ) -> tuple[Asked, Any]:
        """One part of a case, as the graph of its agents or by one of them."""
        if _LED:
            return _work_named(self._person, part, text, self._room, way), None
        return _work(self._person, part, text, context, self._room, way.decider)

    def _case(self, case: UsecaseCase) -> Ran:
        done: list[tuple[Part, Asked]] = []
        contexts: dict[str | None, Any] = {}
        told: list[str] = []
        before: list[str] = []
        wanted, own = needs(case.id, self._systems), words(case.id, self._systems)
        decider = Decider(case, wanted, is_read)
        for number, part in enumerate(_split(case, _PACKS)):
            text = _spoken(part, own, number, before)
            held, contexts[part.template] = self._work(
                part, text, contexts.get(part.template), _Way(own, decider)
            )
            told.append(text)
            before += held.answers[-1:]
            done.append((part, held))
        if case.id == sources.CASE:
            told.append(sources.held(self._systems))
        values = must_name(case.id, self._systems)
        return Ran(case, done, wanted, values, "\n".join(told))


def _steered(port: int) -> list[dict[str, Any]]:
    entry = {"id": MODEL, "base_url": f"http://127.0.0.1:{port}/v1"}
    keys = ("initial", "ceiling", "cell_ceiling", "group_slots")
    capacity = {"group": "steered", "min": 1, **dict.fromkeys(keys, PLACES)}
    return [{**entry, "api_key_env": "ARBORA_BOOT_MODEL_KEY", "capacity": capacity}]


async def _attach(runtime: Runtime, room: Path) -> None:
    """What the person did on arbora's page before: two databases are their sources."""
    # The engine knows the person by the directory entry of ``enter_people``.
    tenant = (f"tenant:{real_boot.TENANT}",)
    async with runtime.as_principal(_ASKS, "federation:admin", roles=tenant) as client:
        await sources.attach(client, TENANT_GRAPH, room)


@dataclass(frozen=True, slots=True)
class _Rounds:
    cases: list[_Round]
    refused: _Round
    #: What the round ran with; it is read before the start and compared at the end.
    run: dict[str, Any]
    #: The small requests that were sent all the time beside the runs.
    beside: Beside


def _installed(models: str) -> dict[str, str]:
    """The settings for the model of an installation, which can be in a private network."""
    hosts = {str(urlsplit(entry["base_url"]).hostname) for entry in json.loads(models)}
    allowed = ",".join(sorted({"127.0.0.1", *hosts}))
    return {"CHAT_MODELS": models, "MODEL_HTTP_ALLOWED_PRIVATE_HOSTS": allowed}


def _courtesy(models: str) -> Courtesy:
    address = os.environ.get("USE_CASE_METRICS")
    if not os.environ.get("USE_CASE_MODELS"):
        return Courtesy(0, None)
    assert address, "USE_CASE_METRICS is needed beside USE_CASE_MODELS"

    def read() -> tuple[int, int]:
        return counters(httpx.get(address, timeout=10).raise_for_status().text)

    return Courtesy(int(json.loads(models)[0]["capacity"]["ceiling"]), read)


def _room(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The folder of this run, beside its report when it writes one."""
    report = os.environ.get("USE_CASE_REPORT")
    return room_of(report) if report else tmp_path_factory.mktemp("use-cases")


@pytest.fixture(scope="module", autouse=True)
def named() -> Iterator[None]:
    """The catalogue in the arbora under test, when its graphs have to run."""
    with bundled(_CASES) if _LED else nullcontext():
        yield


@pytest.fixture(scope="module")
def rounds(named: None, tmp_path_factory: pytest.TempPathFactory) -> Iterator[_Rounds]:
    room = _room(tmp_path_factory)
    names = {server_of(s.connector) for c in _CASES for s in c.steps if s.connector}
    fleet = CapturedFleet(sorted(names), _PACKS, room)
    orders, port = room / "orders.json", real_boot._free_port()
    given = os.environ.get("USE_CASE_MODELS")
    models = given or json.dumps(_steered(port))
    held: dict[str, Any] = {}
    run = ran_with(models)

    def draw() -> Systems:
        seed = uuid.uuid4().hex
        (room / "seed").write_text(seed)
        systems = Systems(seed)
        sources.fill(room, systems)
        orders.write_text(json.dumps(_marked(ordered(_CASES, systems, _PACKS))))
        return systems

    def before_serve(setup: dict[str, Any]) -> None:
        held.update(issuer=setup["issuer"], runtime=Runtime(setup))
        fleet.before_serve(setup)
        asyncio.run(_prepare(held["runtime"], setup["signer_key"]))
        asyncio.run(enter_people(held["runtime"], OWNER, AGENT, rights=_RIGHTS))

    systems = draw()
    script = Path(__file__).with_name("_use_case_model.py")
    model = subprocess.Popen([sys.executable, str(script), str(port), str(orders)])
    done: list[_Round] = []
    try:
        with real_boot._booted_stack(
            before_serve=before_serve,
            signer_grants=(f"tenant:{real_boot.TENANT}",),
            extra_config=_installed(models),
            engine_env={sources.ENGINE_ROOTS: str(room)},
        ) as stack:
            _until_read(stack, fleet.names)
            person = _Person(stack, held["issuer"])
            person.asks.answer("identity.self.get", {})  # the first sign-in
            asyncio.run(_attach(held["runtime"], room))
            courtesy = _courtesy(models)
            beside = Beside(small_request(stack["base_url"]))
            held["asked"] = lambda: beside.told
            with courtesy.watching(), beside.asking():
                for number in range(1, _ROUNDS + 1):
                    name = f"round-{number}"
                    done.append(_Round(person, fleet, systems, courtesy, name=name))
                    done[-1].run(room)
                    systems = draw()
                (room / "refuses").write_text(_REFUSES)
                one = [case for case in _CASES if case.id == _REFUSED_CASE]
                refused = _Round(person, fleet, systems, courtesy, one)
                refused.run(room)
            _keep_log(stack, room)
            run = _run_of(run, models, room, fleet.names)
            yield _Rounds(done, refused, run, beside)
    finally:
        fleet.stop()
        real_boot._kill(model)
        _report(
            done, _run_of(run, models, room, fleet.names), held.get("asked", dict)()
        )


def _run_of(
    began: dict[str, Any], models: str, room: Path, names: list[str]
) -> dict[str, Any]:
    """What the round ran with, and the digests of what a reader needs beside it."""
    kept = ("changed_meanwhile", "packs", "catalogue_sha256", "server_log_sha256")
    first = {name: value for name, value in began.items() if name not in kept}
    return {
        **at_the_end(first, models),
        "packs": digests(_PACKS, names),
        "catalogue_sha256": file_digest(os.environ.get("USE_CASE_CATALOGUE")),
        "server_log_sha256": file_digest(room / _SERVER_LOG),
    }


def _keep_log(stack: dict[str, Any], room: Path) -> None:
    """Keep what the servers said beside the calls of the run."""
    said = stack["logs"]()
    (room / _SERVER_LOG).write_text(said)
    if other := os.environ.get("USE_CASE_SERVER_LOG"):
        Path(other).write_text(said)


def _until_read(stack: dict[str, Any], names: list[str]) -> None:
    """Wait until arbora has read every connector and proven its release."""

    def all_read() -> bool:
        answer = real_boot._post_op(stack, "fleet.servers", {"limit": 100}, 60)
        rows = {row["name"]: row["pack"] for row in _servers(answer)}
        held["rows"] = rows
        _require_none_rejected(rows)
        return all(rows.get(name) == "admitted" for name in names)

    held: dict[str, Any] = {}
    try:
        real_boot._wait(all_read, timeout=150, what="the connectors", logs=None)
    except BaseException:
        print(held)
        raise


def _require_none_rejected(rows: dict[str, str]) -> None:
    """A rejected pack stays so; waiting for it would only hide the reason."""
    rejected = {name: why for name, why in rows.items() if why.startswith("rejected")}
    assert not rejected, rejected


def _servers(answer: Any) -> list[dict[str, Any]]:
    while isinstance(answer, dict) and "servers" not in answer:
        answer = answer.get("result") or answer.get("value") or {"servers": []}
    return list(answer["servers"])


def _report(done: list[_Round], run: dict[str, Any], asked: Mapping[str, Any]) -> None:
    path = os.environ.get("USE_CASE_REPORT")
    if path:
        rows = [each.told for each in done]
        told = {"judged_by": JUDGED_BY, "run": run, "rounds": rows}
        told["small_requests"] = dict(asked)
        Path(path).write_text(json.dumps(told, indent=1))


def _detours(judged: Sequence[Judged]) -> list[str]:
    """The steered model goes exactly by the steps, so for it another way is a fault."""
    return [] if _FREE else [why for found in judged for why in found.another_way]


@_EVERY_CASE
def test_a_use_case_runs_by_its_steps(case: UsecaseCase, rounds: _Rounds) -> None:
    judged = [each.judged[case.id] for each in rounds.cases]
    for number, found in enumerate(judged, 1):
        print(case.id, number, "findings", found.findings, "failures", found.failures)
        print(case.id, number, "another way", found.another_way)
    passed = [found for found in judged if not found.failures]
    assert len(passed) == len(judged), [found.failures for found in judged]
    assert _detours(judged) == []


def test_the_report_alone_gives_the_same_verdicts(rounds: _Rounds) -> None:
    for each in rounds.cases:
        told = json.loads(json.dumps(each.told))
        again = judged_again(told, _CASES, _PACKS)
        assert {case: asdict(found) for case, found in again.items()} == {
            case: asdict(found) for case, found in each.judged.items()
        }


@pytest.mark.skipif(not _RELEASE, reason="this run does not stand for a release")
def test_the_run_can_stand_for_a_release(rounds: _Rounds) -> None:
    assert lacks(dict(os.environ), rounds.run, len(_CASES)) == []


def test_a_case_whose_connector_refuses_a_step_does_not_pass(rounds: _Rounds) -> None:
    failures = rounds.refused.judged[_REFUSED_CASE].failures
    assert f"step beats: {_REFUSES} was not called" in failures
    assert _invented(failures) == []


def _invented(failures: Sequence[str]) -> list[str]:
    return [why for why in failures if "no tool gave" in why]


@pytest.mark.spec("ARBORA-HOST-R053")
def test_a_small_request_beside_the_runs_is_answered_at_once(rounds: _Rounds) -> None:
    assert rounds.beside.took
    assert rounds.beside.late == [], rounds.beside.told
