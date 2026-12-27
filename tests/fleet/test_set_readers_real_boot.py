"""Who may read a source is changed for real, and only its readers see its records (ARBORA-OPS-R020.6.11)."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any

import pytest

from arbora.api.ops.registry_factory import get_registry
from arbora.security.role_rights import ADMINISTRATOR, PERSON, role_rights
from arbora.security.scope_registry import scope_classes
from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
    TENANT,
    Runtime,
    _prepare,
    enter_people,
    restore_operators,
)
from tests.test_real_boot import (
    ADMINISTRATORS,
    HEAVY_BOOT_TEST_TIMEOUT_S,
    INGEST_CONNECTOR,
    _booted_stack,
)
from tests.test_real_boot_governance import Door

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-OPS-R020.6.11", "ARBORA-IDENTITY-R047"),
]
#: The directory id of ``OWNER``, the one person who is named as a reader.
_READER = "usr:person-0"
_SOURCE = f"{INGEST_CONNECTOR}/items"


def _confirmed(door: Door, op_id: str, params: dict[str, Any]) -> dict[str, Any]:
    headers = {"Idempotency-Key": uuid.uuid4().hex}
    answer = door.post(op_id, params, **headers)
    if answer.status_code == 428:
        headers["Arbora-Plan-Ref"] = answer.json()["error"]["details"]["plan_ref"]
        answer = door.post(op_id, {**params, "require_plan": True}, **headers)
    assert answer.status_code == 200, answer.text
    return dict(answer.json()["result"]["value"])


def _readers(administrator: Door) -> list[str]:
    told = administrator.answer("fleet.status", {})
    status = told.get("value", told)
    return list(status["source_readers"][INGEST_CONNECTOR]["readers"])


def _wait_for_the_source(door: Door) -> None:
    """The packs of the connectors are imported after the start."""
    end = time.monotonic() + 60
    while _SOURCE not in json.dumps(listed := door.answer("ingest.sources.list", {})):
        assert time.monotonic() < end, listed
        time.sleep(0.5)


def _records(door: Door) -> int:
    """How many records of the source this person sees."""
    rows = door.answer("eg.graph.GetNodesByLabel", {"label": "Document", "limit": 50})
    return json.dumps(rows).count(f"connector:{INGEST_CONNECTOR}#mappings/FixtureItem")


def _live(door: Door) -> str:
    """The same source read live: the items, or why the call was refused."""
    tool = "boot_ingest_list_items"
    called = {"server": INGEST_CONNECTOR, "tool": tool, "arguments": {}}
    answer = door.post("fleet.call", called)
    if answer.status_code == 200:
        return "read"
    return str(answer.json()["error"]["details"]["reason"])


def _offered(door: Door) -> bool:
    asked = {"query": "boot ingest list items", "kinds": ["tool"]}
    found = door.answer("fleet.catalog.search", asked)
    return INGEST_CONNECTOR in json.dumps(found)


def _live_of(*doors: Door) -> list[str]:
    return [_live(door) for door in doors]


def _offered_to(*doors: Door) -> list[bool]:
    return [_offered(door) for door in doors]


def test_new_readers_see_the_records_and_a_person_outside_sees_none() -> None:
    held: dict[str, Any] = {}
    rights = role_rights(list(get_registry()), scope_classes())

    def two_people(setup: dict[str, Any]) -> None:
        held["issuer"], held["runtime"] = setup["issuer"], Runtime(setup)
        asyncio.run(_prepare(held["runtime"], setup["signer_key"]))
        asyncio.run(enter_people(held["runtime"], OWNER, AGENT, rights=rights[PERSON]))
        asyncio.run(restore_operators(held["runtime"]))

    with _booted_stack(
        before_serve=two_people, signer_grants=(f"tenant:{TENANT}",)
    ) as stack:

        def door(name: str, *roles: str) -> Door:
            signed = {"roles": roles, "session_ref": uuid.uuid4().hex}
            return Door(stack, lambda: held["issuer"].token(name, **signed))

        chief = door("a-chief", ADMINISTRATORS, *rights[ADMINISTRATOR])
        reader, outside = (door(name, *rights[PERSON]) for name in (OWNER, AGENT))
        sync = {"source_id": _SOURCE, "mode": "full"}
        _wait_for_the_source(chief)
        first = _confirmed(chief, "ingest.sources.sync", sync)
        assert first["status"] == "completed", stack["logs"]()
        # The records are for the administrators, and neither of these two is one.
        assert [_records(each) for each in (reader, outside)] == [0, 0]
        # One rule for the records and for a live call with the login of the installation.
        closed = "not_a_reader_of_this_server"
        assert _live_of(chief, reader, outside) == [
            "read",
            closed,
            closed,
        ]
        assert _offered_to(chief, reader) == [True, False]
        before = _readers(chief)
        assert _READER not in before

        params = {
            "name": INGEST_CONNECTOR,
            "readers": [_READER],
            "replaces": before,
        }
        done = _confirmed(chief, "fleet.server.set_readers", params)
        assert done["readers"] == [_READER]
        # What counts is what another request reads back, not what the change said.
        assert _readers(chief) == [_READER]

        [again] = [
            each
            for each in done["send_again"]
            if each["params"]["source_id"] == _SOURCE
        ]
        assert _confirmed(chief, again["op"], again["params"])["status"] == "completed"
        assert _records(reader) == 3, stack["logs"]()
        assert _records(outside) == 0
        # Nobody named the writers: they are the administrators still, and a writer reads.
        assert _live_of(chief, reader, outside) == [
            "read",
            "read",
            closed,
        ]
        assert _offered_to(reader, outside) == [True, False]
