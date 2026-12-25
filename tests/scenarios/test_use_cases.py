"""Every use case of the catalogue through the real way (ARBORA-ACCEPTANCE-R007).

A person starts the agent that the case names from its template, at the door of a served
arbora with a real engine. The released connectors are served from their packs, before
invented systems. The cases run at the same time, so the places of the model are shared.

``USE_CASE_PACKS`` names the directory of the packs, and ``USE_CASE_CATALOGUE`` the
catalogue. The model is a steered one, which proves the way. ``USE_CASE_MODELS`` holds a
``CHAT_MODELS`` value instead, for the model of an installation. ``USE_CASE_ROUNDS`` runs
every case so many times. ``USE_CASE_METRICS`` is the address of the counters of that
model's server. ``USE_CASE_REPORT`` is the file for the measured values.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from itertools import chain
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest

from arbora.api.ops.registry_factory import get_registry
from arbora.usecase.catalogue import CaseStep, UsecaseCase
from tests import test_real_boot as real_boot
from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
    TENANT_GRAPH,
    Runtime,
    _prepare,
    enter_people,
)
from tests.scenarios import _use_case_sources as sources
from tests.scenarios._use_case_fleet import CapturedFleet, server_of
from tests.scenarios._use_case_model import MODEL, PART
from tests.scenarios._use_case_parts import (
    SAID,
    Asked,
    Judged,
    Part,
    judge,
    missing_names,
    must_name,
    parts,
)
from tests.scenarios._use_case_places import Courtesy, OthersWait, counters
from tests.scenarios._use_case_systems import Systems
from tests.test_real_boot_governance import PERSON_ROLES, Door

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.spec("ARBORA-ACCEPTANCE-R007"),
    pytest.mark.skipif(
        not {"USE_CASE_PACKS", "USE_CASE_CATALOGUE"} <= os.environ.keys(),
        reason="no use case ran: USE_CASE_PACKS and USE_CASE_CATALOGUE are not given",
    ),
]

_PACKS = Path(os.environ.get("USE_CASE_PACKS", "."))
_ROUNDS = int(os.environ.get("USE_CASE_ROUNDS", "1"))
_ENDED = {"done", "failed"}
#: The turns that a person gives one part: the question and the answers to its questions.
_TURNS = 6
_PART_LIMIT_S = 1500.0


def _catalogue() -> list[UsecaseCase]:
    path = os.environ.get("USE_CASE_CATALOGUE")
    held = json.loads(Path(path).read_text())["use_cases"] if path else []
    cases = [UsecaseCase.model_validate(sources.with_steps(case)) for case in held]
    return [case for case in cases if case.availability == "works_today"]


_CASES = _catalogue()
#: The case that runs once more with a connector that refuses one of its reads.
_REFUSED_CASE = "outage-or-flapping"
_REFUSES = "uptime_kuma_get_important_heartbeats"
_EVERY_CASE = pytest.mark.parametrize("case", _CASES, ids=[case.id for case in _CASES])


class _Person:
    """One person who asks, and another one who answers the questions of arbora."""

    def __init__(self, stack: dict[str, Any], issuer: Any) -> None:
        def door(name: str) -> _Rpc:
            return _Rpc(stack, lambda: issuer.token(name, roles=PERSON_ROLES))

        self.asks, self.decides, self._stack = door(AGENT), door(OWNER), stack

    def _keyed(self, door: Door, op_id: str, params: dict[str, Any]) -> Any:
        """A call of a person; a preview that arbora shows first is accepted as it is."""
        headers = {"Idempotency-Key": uuid.uuid4().hex}
        answer = door.post(op_id, params, **headers)
        if answer.status_code == 428:
            plan = answer.json()["error"]["details"]["plan_ref"]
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

    def state(self, task: str) -> dict[str, Any]:
        return dict(self.asks.answer("agents.tasks.get", {"task_id": task})["value"])

    def cancel(self, task: str) -> None:
        self._keyed(self.asks, "agents.tasks.cancel", {"task_id": task})

    def calls(self, run: str, task: str) -> list[dict[str, Any]]:
        """The calls of the run, each by its tool or by the operation of arbora."""
        wanted = {"run_id": run, "task_id": task, "limit": 1000}
        read = self.asks.answer("runs.calls", wanted)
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

    def approve(self, approval: str) -> None:
        wanted = {"approval_id": approval}
        item = self.decides.answer("approvals.get", wanted)["item"]
        if item["state"] != "pending":
            return
        decision = {"decision": "approved", "reason": "the case says so"}
        decision["plan_digest"] = item["plan_digest"]
        self._keyed(self.decides, "approvals.decide", {**wanted, **decision})


class _Rpc(Door):
    """The door with the A2A way beside it."""

    def rpc(self, body: dict[str, Any]) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._token()}"}
        url = f"{self._stack['base_url']}/a2a"
        return dict(httpx.post(url, json=body, headers=headers, timeout=120).json())


def _ended(person: _Person, task: str, room: Courtesy) -> dict[str, Any]:
    ends = time.monotonic() + _PART_LIMIT_S
    state = person.state(task)
    while state["state"] not in _ENDED:
        assert time.monotonic() < ends, f"no end: {state}"
        try:
            room.require()
        except OthersWait:
            person.cancel(task)
            raise
        time.sleep(0.5)
        state = person.state(task)
    return state


def _turn(
    person: _Person, part: Part, text: str, held: Asked, context: Any, room: Courtesy
) -> Any:
    """One run to its end; the questions that it left open are answered afterwards."""
    with room.turn():
        task = person.start(part, text, context)
        held.tasks.append(task["id"])
        state = _ended(person, task["id"], room)
    assert (state["template"] or {}).get("template_id") == part.template, state
    held.states.append("completed" if state["state"] == "done" else state["error_code"])
    calls = person.calls(state["run_id"], task["id"])
    held.calls += calls
    held.answers.append(person.answer_of(task["id"]))
    waiting = {c["approval_id"]: c["tool"] for c in calls if c.get("approval_id")}
    for approval, tool in waiting.items():
        held.questions.append(tool)
        held.approved.setdefault(tool, []).append(time.time())
        person.approve(approval)
    return task.get("contextId"), bool(waiting)


def _work(
    person: _Person, part: Part, text: str, context: Any, room: Courtesy
) -> tuple[Asked, Any]:
    held, began = Asked(), time.monotonic()
    try:
        for _ in range(_TURNS):
            context, waits = _turn(person, part, text, held, context, room)
            if not waits:
                break
            text = "I approved what you asked for. Please go on."
    except (AssertionError, OthersWait) as failed:
        held.error = str(failed)[:1500]
    held.seconds = round(time.monotonic() - began, 1)
    return held, context


def _spoken(case: UsecaseCase, part: Part, number: int, before: list[str]) -> str:
    """What the person says: the question, their own words and what is known by now."""
    said = [case.question, SAID.get(case.id, "")]
    if len(before) or part.template is None:
        labels = "; ".join(step.label for step in part.steps)
        said.append(f"Your part now: {labels}.")
    if before:
        said.append("What is known by now:\n" + "\n".join(before))
    said.append(f"({PART}{case.id}/{number})")
    return "\n\n".join(filter(None, said))


def _ordered(cases: list[UsecaseCase], systems: Systems) -> dict[str, Any]:
    """The calls that the steered model makes for each part of each case."""
    return {
        f"{case.id}/{number}": [
            *chain.from_iterable(_orders(step, systems) for step in part.tools)
        ]
        for case in cases
        for number, part in enumerate(parts(case, _PACKS))
    }


def _orders(step: CaseStep, systems: Systems) -> list[dict[str, Any]]:
    """The calls of the steered model for one step."""
    if not step.connector:
        operation = get_registry().get(step.tool)
        assert operation is not None, step.tool
        verb = operation.verb.value
        asked = sources.QUERIES if step.id == "ask" else ({},)
        return [{"verb": verb, "op": step.tool, "params": params} for params in asked]
    arguments = _arguments(step.id, step.tool, systems)
    server = server_of(step.connector)
    return [{"server": server, "tool": step.tool, "arguments": arguments}]


def _arguments(step: str, tool: str, s: Systems) -> dict[str, Any]:
    account = {"realm": "main", "user_id": s.person}
    repository = {"owner": "studio", "repo": "billing"}
    kept: dict[str, dict[str, Any]] = {
        "listmonk_get_list": {"list_id": s.list_id},
        "listmonk_get_campaign": {"campaign_id": s.campaign_id},
        "listmonk_start_campaign": {"campaign_id": s.campaign_id},
        "listmonk_create_campaign": {"data": {"name": "Spring update"}},
        "lgtm_create_silence": {
            "matchers": [{"name": "alertname", "value": s.alert, "isRegex": False}],
            "starts_at": s.moment(0),
            "ends_at": s.moment(120),
            "comment": "repeats",
            "created_by": "Ada",
        },
        "paperless_ngx_global_search": {"query": "electricity march"},
        "paperless_ngx_get_document": {"document_id": s.document},
        "paperless_ngx_bulk_edit_documents": {
            "documents": [s.document],
            "method": "add_tag",
        },
        "plane_list_cycles": {"project_id": s.project},
        "plane_list_work_items": {"project_id": s.project},
        "plane_list_cycle_work_items": {"project_id": s.project, "cycle_id": s.cycle},
        "nextcloud_list_events": {"calendar_url": "https://cloud.test/calendars/work/"},
        "vaultwarden_maintenance_plan_deduplication": {"loose": step == "near"},
        "mattermost_get_channel_by_name_for_team_name": {
            "team_name": "platform",
            "channel_name": "operations" if step == "src" else "managers",
        },
        "mattermost_get_posts_for_channel": {"channel_id": "ch-operations"},
        "mattermost_create_post": {"channel_id": "ch-managers", "message": "Summary"},
        "github_get_pull_requests": repository,
        "github_list_check_runs_for_ref": {**repository, "ref": "main"},
        "github_merge_pull_request": {**repository, "number": s.issue},
        "github_create_issue": {**repository, "title": "A gap"},
        "github_get_org_members": {"org": "studio"},
        "github_remove_organization_member": {"org": "studio", "username": "jdoe-dsgn"},
        "emerald_exchange_get_quote": {"symbol": "HRBR"},
        "emerald_exchange_get_stock_news": {
            "symbol": "HRBR",
            "start": s.day(-3),
            "end": s.day(0),
            "license_tag": "personal",
            "mode": "latest",
        },
        "sm_service_restart_service": {"service_name": "media-indexer"},
        "erpnext_create_document": {"doctype": "Payment Entry", "data": {"party": "x"}},
        "erpnext_submit_document": {"doctype": "Payment Entry", "name": "ACC-PAY-1"},
        "keycloak_list_users": {"realm": "main", "search": "jdoe-design"},
        "keycloak_get_user": account,
        "keycloak_delete_user": account,
        "web_search": {"query": "Lanternflow"},
        "web_fetch": {"request": {"url": "https://lanternflow.test/features"}},
    }
    if tool == "erpnext_list_documents":
        kinds = {
            "invoices": "Sales Invoice",
            "stock": "Bin",
            "owed": "Purchase Invoice",
        }
        return {"doctype": kinds[step]}
    return kept.get(tool, {})


class _Round:
    """The cases once, at the same time, on one set of values."""

    def __init__(
        self,
        person: _Person,
        fleet: CapturedFleet,
        systems: Systems,
        room: Courtesy,
        cases: list[UsecaseCase] = _CASES,
    ) -> None:
        self._person, self._fleet, self._systems = person, fleet, systems
        self._room, self._cases, self._began = room, cases, time.time()
        self.judged: dict[str, Judged] = {}
        self.measured: dict[str, Any] = {}

    def run(self) -> None:
        with ThreadPoolExecutor(max(1, len(self._cases))) as pool:
            ended = pool.map(self._case, self._cases)
            for case, done in zip(self._cases, ended, strict=True):
                self.judged[case.id], self.measured[case.id] = done

    def _case(self, case: UsecaseCase) -> tuple[Judged, Any]:
        done: list[tuple[Part, Asked]] = []
        contexts: dict[str | None, Any] = {}
        told: list[str] = []
        before: list[str] = []
        for number, part in enumerate(parts(case, _PACKS)):
            text = _spoken(case, part, number, before)
            known = contexts.get(part.template)
            held, contexts[part.template] = _work(
                self._person, part, text, known, self._room
            )
            told.append(text)
            before += held.answers[-1:]
            done.append((part, held))
        reached = [c for c in self._fleet.calls() if c["at"] >= self._began]
        values = must_name(case.id, self._systems)
        known = "\n".join([*told, sources.held(self._systems)])
        judged = judge(done, known, reached, values)
        judged.failures += self._without_tools(case)
        return judged, [asdict(held) for _, held in done]

    @staticmethod
    def _without_tools(case: UsecaseCase) -> list[str]:
        named = any(step.tool or step.operation for step in case.steps)
        return [] if named else ["the case names no tool and no operation of its steps"]


def _steered(port: int) -> list[dict[str, Any]]:
    entry = {"id": MODEL, "base_url": f"http://127.0.0.1:{port}/v1"}
    keys = ("initial", "ceiling", "cell_ceiling", "group_slots")
    capacity = {"group": "steered", "min": 1, **dict.fromkeys(keys, 4)}
    return [{**entry, "api_key_env": "ARBORA_BOOT_MODEL_KEY", "capacity": capacity}]


async def _attach(runtime: Runtime, room: Path) -> None:
    """What the person did on arbora's page before: two databases are their sources."""
    async with runtime.as_principal(AGENT, "federation:admin") as client:
        await sources.attach(client, TENANT_GRAPH, room)


@dataclass(frozen=True, slots=True)
class _Rounds:
    cases: list[_Round]
    refused: _Round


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


@pytest.fixture(scope="module")
def rounds(tmp_path_factory: pytest.TempPathFactory) -> Iterator[_Rounds]:
    room = tmp_path_factory.mktemp("use-cases")
    names = {server_of(s.connector) for c in _CASES for s in c.steps if s.connector}
    fleet = CapturedFleet(sorted(names), _PACKS, room)
    orders, port = room / "orders.json", real_boot._free_port()
    given = os.environ.get("USE_CASE_MODELS")
    models = given or json.dumps(_steered(port))
    held: dict[str, Any] = {}

    def draw() -> Systems:
        seed = uuid.uuid4().hex
        (room / "seed").write_text(seed)
        systems = Systems(seed)
        sources.fill(room, systems)
        orders.write_text(json.dumps(_ordered(_CASES, systems)))
        return systems

    def before_serve(setup: dict[str, Any]) -> None:
        held["issuer"] = setup["issuer"]
        fleet.before_serve(setup)
        asyncio.run(_prepare(Runtime(setup), setup["signer_key"]))
        asyncio.run(enter_people(Runtime(setup), OWNER, AGENT))
        asyncio.run(_attach(Runtime(setup), room))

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
            courtesy = _courtesy(models)
            with courtesy.watching():
                for _ in range(_ROUNDS):
                    done.append(_Round(person, fleet, systems, courtesy))
                    done[-1].run()
                    systems = draw()
                (room / "refuses").write_text(_REFUSES)
                one = [case for case in _CASES if case.id == _REFUSED_CASE]
                refused = _Round(person, fleet, systems, courtesy, one)
                refused.run()
            yield _Rounds(done, refused)
            print(stack["logs"]()[-20_000:])
    finally:
        fleet.stop()
        real_boot._kill(model)
        _report(done)


def _until_read(stack: dict[str, Any], names: list[str]) -> None:
    """Wait until arbora has read every connector and proven its release."""

    def all_read() -> bool:
        answer = real_boot._post_op(stack, "fleet.servers", {"limit": 100}, 60)
        rows = {row["name"]: row["pack"] for row in _servers(answer)}
        held["rows"] = rows
        return all(rows.get(name) == "admitted" for name in names)

    held: dict[str, Any] = {}
    try:
        real_boot._wait(all_read, timeout=300, what="the connectors", logs=None)
    except BaseException:
        print(held)
        raise


def _servers(answer: Any) -> list[dict[str, Any]]:
    while isinstance(answer, dict) and "servers" not in answer:
        answer = answer.get("result") or answer.get("value") or {"servers": []}
    return list(answer["servers"])


def _report(done: list[_Round]) -> None:
    path = os.environ.get("USE_CASE_REPORT")
    if path:
        rows = [
            {"judged": {k: asdict(v) for k, v in r.judged.items()}, "runs": r.measured}
            for r in done
        ]
        Path(path).write_text(json.dumps(rows, indent=1))


@_EVERY_CASE
def test_the_catalogue_names_only_what_exists(case: UsecaseCase) -> None:
    assert missing_names(case, _PACKS) == []


@_EVERY_CASE
def test_a_use_case_runs_by_its_steps(case: UsecaseCase, rounds: _Rounds) -> None:
    judged = [each.judged[case.id] for each in rounds.cases]
    for number, found in enumerate(judged, 1):
        print(case.id, number, "findings", found.findings, "failures", found.failures)
    passed = [found for found in judged if not found.failures]
    assert len(passed) == len(judged), [found.failures for found in judged]


def test_a_case_whose_connector_refuses_a_step_does_not_pass(rounds: _Rounds) -> None:
    failures = rounds.refused.judged[_REFUSED_CASE].failures
    assert f"step beats: {_REFUSES} was not called" in failures
