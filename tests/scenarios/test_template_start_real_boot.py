"""A person starts an agent from an imported template (ARBORA-BUILTIN-R096).

The released connectors are served from their packs, before invented systems. Arbora has
them imported by the engine, and nothing here writes a template. The model is steered, so
this proves the way of a call and nothing about how well an agent works.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Any, cast

import pytest

from tests import test_real_boot as real_boot
from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
    Runtime,
    _prepare,
    enter_people,
    restore_operators,
)
from tests.scenarios import test_use_cases as cases
from tests.scenarios._use_case_fleet import CapturedFleet, pack_index, with_agent
from tests.scenarios._use_case_parts import Part
from tests.scenarios._use_case_systems import Systems

_PACKS = Path(os.environ.get("USE_CASE_PACKS", "."))
_NAMES = ["uptime-kuma", "listmonk-mcp"]
pytestmark = [
    pytest.mark.timeout(real_boot.HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.real_boot,
    pytest.mark.spec("ARBORA-BUILTIN-R096"),
    pytest.mark.skipif(
        not all((_PACKS / f"{name}.gz").exists() for name in _NAMES),
        reason="USE_CASE_PACKS names no folder with the packs of the connectors",
    ),
]
_READER = "uptime-kuma/uptime-kuma-agent-service-reliability-engineer"
_MAILER = "listmonk-mcp/listmonk-mcp-operator"
_NO_ROOM = cases.Courtesy(0, None)


def _orders(systems: Systems) -> dict[str, Any]:
    kuma: dict[str, Any] = {"server": "uptime-kuma", "arguments": {}}
    mail = {"server": "listmonk-mcp"}
    campaign = {"campaign_id": systems.campaign_id}
    return {
        "read/0": [{**kuma, "tool": "uptime_kuma_get_monitors"}],
        "act/0": [
            {**mail, "tool": "listmonk_start_campaign", "arguments": campaign},
        ],
        "beyond/0": [{**mail, "tool": "listmonk_get_lists", "arguments": {}}],
    }


@contextmanager
def _steered(port: int, orders: Path) -> Iterator[None]:
    script = Path(__file__).with_name("_use_case_model.py")
    model = subprocess.Popen([sys.executable, str(script), str(port), str(orders)])
    try:
        yield
    finally:
        real_boot._kill(model)


def _logs(folder: Path) -> str:
    """What every arbora process of the stack wrote."""
    logs = sorted(folder.glob("arbora*.log"))
    return "\n".join(log.read_text(errors="replace") for log in logs)


@contextmanager
def _served(
    tmp_path: Path,
    model: Callable[[int, Path], AbstractContextManager[None]] = _steered,
    people: Sequence[str] = (OWNER, AGENT),
) -> Iterator[tuple[Any, CapturedFleet, Any]]:
    """A person before a served arbora with two released connectors and a steered model."""
    (tmp_path / "seed").write_text("first")
    fleet, port = CapturedFleet(_NAMES, _PACKS, tmp_path), real_boot._free_port()
    orders = tmp_path / "orders.json"
    orders.write_text(json.dumps(_orders(Systems("first"))))
    held: dict[str, Any] = {}

    def before_serve(setup: dict[str, Any]) -> None:
        held.update(issuer=setup["issuer"], config_dir=setup["config_dir"])
        fleet.before_serve(setup)
        asyncio.run(_prepare(Runtime(setup), setup["signer_key"]))
        asyncio.run(enter_people(Runtime(setup), *people))
        asyncio.run(restore_operators(Runtime(setup)))

    try:
        with (
            model(port, orders),
            real_boot._booted_stack(
                before_serve=before_serve,
                signer_grants=(f"tenant:{real_boot.TENANT}",),
                extra_config=cases._installed(json.dumps(cases._steered(port))),
            ) as stack,
        ):
            stack["config_dir"] = held["config_dir"]
            try:
                cases._until_read(stack, _NAMES)
                yield cases._Person(stack, held["issuer"]), fleet, stack
            finally:
                if kept := os.environ.get("USE_CASE_SERVER_LOG"):
                    Path(kept).write_text(_logs(stack["log_path"].parent))
    finally:
        fleet.stop()


def _run(
    person: Any, order: str, template: str, context: str | None = None, text: str = ""
) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    """One run to its end: its record, its calls and the id of the conversation."""
    part = Part(cast(Any, None), template, ())
    task = person.start(part, text or f"Go ({cases.PART}{order})", context)
    state = cases._ended(person, task["id"], _NO_ROOM, [])
    calls = person.calls(state["run_id"], task["id"])
    print(json.dumps([order, state, calls]), person.answer_of(task["id"])[:900])
    return state, calls, str(task["contextId"])


def _again(person: Any, state: dict[str, Any]) -> tuple[Any, list[dict[str, Any]]]:
    """The record of an ended run and its calls, as they are now."""
    now = person.state(state["task_id"], [])
    return now, person.calls(state["run_id"], state["task_id"])


def _limits_and_origin(person: Any) -> None:
    state, calls, _context = _run(person, "beyond/0", _READER)
    made_of = state["template"]
    assert made_of["template_id"] == _READER
    assert made_of["entry_revision"] and made_of["definition_digest"]
    assert [call["outcome"] for call in calls] == ["beyond_limits"]


def _approved_call_arrives_once(person: Any, fleet: CapturedFleet) -> None:
    first, calls, context = _run(person, "act/0", _MAILER)
    assert (first["state"], first["message"]) == (
        "open_questions",
        "Ended, 1 question to you is open.",
    )
    [question] = first["open_questions"]
    assert question["state"] == "open" and calls[0]["outcome"] == "asked"
    assert not fleet.calls()

    person.approve(question["approval_id"])
    now, _calls = _again(person, first)
    assert now["open_questions"][0]["state"] == "approved"

    go_on = "I approved it. Please go on."
    sent, calls, _context = _run(person, "act/0", _MAILER, context, go_on)
    assert sent["state"] == "done"
    answered = [(c["outcome"], c["answers"]) for c in calls]
    assert answered == [("ok", question["approval_id"])]
    _run(person, "act/0", _MAILER, context, go_on)
    assert [call["tool"] for call in fleet.calls()] == ["listmonk_start_campaign"]

    # The run that asked is done now, and its own record says how its call ended.
    now, calls = _again(person, first)
    assert (now["state"], now["open_questions"]) == ("done", [])
    assert [c["outcome"] for c in calls] == ["asked", "ok"]
    assert calls[1]["answers"] == question["approval_id"]


def _refused_call_never_leaves(person: Any, fleet: CapturedFleet) -> None:
    before = len(fleet.calls())
    asked, _calls, context = _run(person, "act/0", _MAILER)
    person.refuse(asked["open_questions"][0]["approval_id"])
    now, _calls = _again(person, asked)
    assert now["open_questions"] == []
    _state, calls, _context = _run(person, "act/0", _MAILER, context, "Please go on.")
    assert len(fleet.calls()) == before, calls


def _approved(person: Any) -> tuple[dict[str, Any], str]:
    """A run whose question a person has approved, and its conversation."""
    asked, _calls, context = _run(person, "act/0", _MAILER)
    person.approve(asked["open_questions"][0]["approval_id"])
    return asked, context


def _restart_keeps_the_approved_call(
    person: Any, fleet: CapturedFleet, stack: Any
) -> None:
    before = len(fleet.calls())
    _asked, context = _approved(person)
    stack["restart_arbora"]()
    cases._until_read(stack, _NAMES)
    _run(person, "act/0", _MAILER, context, "Please go on.")
    assert len(fleet.calls()) == before + 1


def _tightened_release_binds_at_once(
    person: Any, fleet: CapturedFleet, stack: Any, room: Path
) -> None:
    before = len(fleet.calls())
    asked, context = _approved(person)
    tight, pack = room / "tightened", "listmonk-mcp.gz"
    shutil.copytree(_PACKS, tight)
    prompt, tool = "listmonk-mcp-operator", "listmonk_start_campaign"
    agent = pack_index(_PACKS / pack)["prompt", prompt]["body"]["agent"]
    rules = agent["guardrails"]
    asks = [rule for rule in rules["approval_required"] if tool not in rule]
    less = {
        "tools": [name for name in agent["tools"] if name != tool],
        "guardrails": {**rules, "approval_required": asks},
    }
    with_agent(_PACKS / pack, prompt, less, tight / pack)
    fleet.replace(tight, "1.0.1")
    stack["restart_arbora"]()
    cases._until_read(stack, _NAMES)

    # Nobody was asked again, and the new limits hold for the approved call as well.
    after, calls, _context = _run(person, "act/0", _MAILER, context, "Please go on.")
    assert after["template"]["entry_revision"] > asked["template"]["entry_revision"]
    assert [call["outcome"] for call in calls] == ["beyond_limits"]
    assert len(fleet.calls()) == before


@pytest.mark.spec("ARBORA-A2A-R040")
@pytest.mark.spec("ARBORA-A2A-R039")
def test_a_person_starts_an_imported_agent_and_answers_it(tmp_path: Path) -> None:
    with _served(tmp_path) as (person, fleet, stack):
        _limits_and_origin(person)
        _approved_call_arrives_once(person, fleet)
        _refused_call_never_leaves(person, fleet)
        _restart_keeps_the_approved_call(person, fleet, stack)
        _tightened_release_binds_at_once(person, fleet, stack, tmp_path)
