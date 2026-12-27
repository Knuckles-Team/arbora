"""A person without any audit right changes things, and the entry names them.

ARBORA-OPS-R036.1 over the real engine: the process writes each entry, the person can not.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import msgpack
import pytest

from arbora.api.ops.registry_factory import get_registry
from arbora.security.role_rights import EDITOR, PERSON, role_rights
from arbora.security.scope_registry import scope_classes
from tests import test_real_boot as boot

pytestmark = boot.pytestmark

#: What an ordinary person holds; nothing here writes an audit entry.
EVERYDAY = (
    "arbora:caller",
    "kg:read",
    "kg:write",
    "kv:read",
    "kv:write",
    "node:read",
    "query:unified",
    "work:read",
    "work:write",
)
PEOPLE = ("ada", "bert")


async def _as(
    stack: dict[str, Any],
    principal: str,
    scopes: tuple[str, ...],
    call: Callable[[Any], Awaitable[Any]],
) -> Any:
    from medulla import MedullaClient

    client = await MedullaClient.connect(
        socket_path=stack["socket_path"],
        auth_secret=stack["secret"],
        graph_name=boot.TENANT_GRAPH,
        verified_context={
            "principal": principal,
            "agent_id": principal,
            "tenant": boot.TENANT,
            "audience": boot.AUDIENCE,
            "policy_version": boot.POLICY_VERSION,
            "roles": list(scopes),
            "scopes": list(scopes),
            "delegation": [],
        },
    )
    try:
        return await call(client)
    finally:
        await client.close()


async def _enroll(
    stack: dict[str, Any],
    signer_key: str,
    people: tuple[str, ...] = PEOPLE,
    roles: tuple[str, ...] = (),
) -> None:
    """Let these people into the tenant; the engine refuses everybody else each call."""

    async def register(client: Any) -> None:
        for person in people:
            await client.consensus.register_identity(
                person,
                "Agent",
                [],
                [f"tenant:{boot.TENANT}", *roles],
                signer_id=boot.PROCESS_SUBJECT,
                signer_key=signer_key,
            )

    async def open_graph(client: Any) -> None:
        # A person of the identity store gets this from the role of their tenant alone. Here
        # the engine knows the person only from its older register, so the role needs a grant.
        for access in ("Read", "Write"):
            await client.rbac.add_grant(
                f"tenant:{boot.TENANT}", {"Graph": boot.TENANT_GRAPH}, access
            )

    await _as(stack, boot.PROCESS_SUBJECT, ("kg:admin", "kg:write"), open_graph)
    await _as(stack, boot.PROCESS_SUBJECT, ("security:admin",), register)


async def _forge(client: Any) -> Any:
    return await client.admin.audit_append(
        op="preferences.set",
        surface="http",
        params_sha256="a" * 64,
        status="reserved",
        request_id=uuid.uuid4().hex,
        audit_class="event",
    )


async def _entries(stack: dict[str, Any]) -> list[str]:
    async def read(client: Any) -> Any:
        return await client.admin.audit_list(chain="graph")

    scopes = (*boot.ROLES, "audit:operator")
    page = await _as(stack, boot.PROCESS_SUBJECT, scopes, read)
    return [str(record["event_line"]) for record in page["records"]]


# spec: ARBORA-OPS-R036.1
@pytest.mark.spec("ARBORA-OPS-R036.1")
def test_an_everyday_person_changes_things_and_the_entry_names_them() -> None:
    held: dict[str, Any] = {}
    with boot._booted_stack(
        before_serve=held.update, signer_grants=(f"tenant:{boot.TENANT}",)
    ) as stack:
        asyncio.run(_enroll(stack, held["signer_key"]))
        # Both use one idempotency key: neither may take the place of the other's entry.
        request_id = uuid.uuid4().hex
        for person in PEOPLE:
            token = held["issuer"].token(person, roles=EVERYDAY)
            boot._post_op_keyed(
                {**stack, "token": token},
                "preferences.set",
                {"value": {"theme": person}},
                **{"Idempotency-Key": request_id},
            )
        lines = [line for line in asyncio.run(_entries(stack)) if "preferences" in line]
        for person in PEOPLE:
            who = boot._person_id(stack, person)
            named = [line for line in lines if f"=actor={who};" in line]
            assert len(named) >= 2, json.dumps(lines, indent=1)
        # The person has no way to such an entry of their own.
        with pytest.raises(Exception, match="ACCESS_DENIED|PERMISSION|SCOPE"):
            asyncio.run(_as(stack, PEOPLE[0], EVERYDAY, _forge))


# spec: ARBORA-OPS-R020.6.2, ARBORA-HOST-R037.3
@pytest.mark.spec("ARBORA-OPS-R020.6.2")
@pytest.mark.spec("ARBORA-HOST-R037.3")
@pytest.mark.spec("ARBORA-OPS-R020.6.14")
def test_a_person_syncs_a_source_that_nobody_opened_before() -> None:
    """The person submits the job; the host reads the release record and works on the job."""
    source = {"source_id": SOURCE}
    held: dict[str, Any] = {}

    def open_to_everybody(setup: dict[str, Any]) -> None:
        held.update(setup)
        fleet = setup["config_dir"] / "mcp_config.json"
        document = json.loads(fleet.read_text())
        lists = {"readers": ["everybody"], "writers": ["everybody"]}
        document["mcpServers"][boot.INGEST_CONNECTOR].update(lists)
        fleet.write_text(json.dumps(document))

    with boot._booted_stack(
        before_serve=open_to_everybody, signer_grants=(f"tenant:{boot.TENANT}",)
    ) as stack:
        asyncio.run(_enroll(stack, held["signer_key"]))
        editor = role_rights(list(get_registry()), scope_classes())[EDITOR]
        token = held["issuer"].token(PEOPLE[0], roles=editor)
        person = {**stack, "token": token}
        _the_source_is_named_from_the_start(person)
        synced = boot._post_op_keyed(
            person, "ingest.sources.sync", {**source, "mode": "full"}
        )
        receipt = synced["result"]["value"]
        assert receipt["status"] == "completed", (receipt, stack["logs"]())
        job = {"job_id": receipt["job_id"]}
        seen = boot._post_op(person, "ingest.jobs.status", job)["result"]["value"]
        assert seen["state"] == "completed", seen
        _jobs_are_asked_for_by_each_person(stack, held["issuer"], editor, job)


SOURCE = f"{boot.INGEST_CONNECTOR}/items"


def _the_source_is_named_from_the_start(person: Any) -> None:
    """While arbora still reads the connector, the list says that it is missing."""
    ends = time.monotonic() + 60
    while True:
        listed = boot._post_op(person, "ingest.sources.list", {})["result"]["value"]
        if SOURCE in {source["source_id"] for source in listed["sources"]}:
            return
        assert boot.INGEST_CONNECTOR in listed["unavailable"], listed
        assert time.monotonic() < ends, listed
        time.sleep(0.2)


def _only_its_submitter_and_an_administrator_change_it(
    administrator: Any, submitter: Any, other: Any, job: dict[str, str]
) -> None:
    for person in (submitter, administrator):
        ended = boot._post_op_keyed(person, "ingest.jobs.cancel", job)
        assert ended["result"]["value"]["applied"] is False
    boot._post_op_keyed(submitter, "ingest.jobs.prioritize", {**job, "bucket": 1})
    # Nobody else changes the job. A request that went out as the host would be admitted.
    for change, more in (("cancel", {}), ("prioritize", {"bucket": 1})):
        with pytest.raises(AssertionError, match="ACCESS_DENIED|NOT_FOUND"):
            boot._post_op_keyed(other, f"ingest.jobs.{change}", {**job, **more})


def _jobs_are_asked_for_by_each_person(
    stack: dict[str, Any], issuer: Any, rights: Any, job: dict[str, str]
) -> None:
    """The engine judges each person by themselves (ARBORA-OPS-R020.6.14)."""
    first, second = (
        {**stack, "token": issuer.token(person, roles=rights)} for person in PEOPLE
    )
    for person, source in ((second, None), (first, SOURCE), (stack, SOURCE)):
        seen = boot._post_op(person, "ingest.jobs.status", job)["result"]["value"]
        assert (seen["kind"], seen["state"]) == ("sync", "completed"), seen
        # The engine shows what is in a job to its submitter and to an administrator.
        assert seen.get("source_id") == source, seen
        listed = boot._post_op(person, "ingest.jobs.list", {})["result"]["value"]
        assert [row["job_id"] for row in listed["jobs"]] == [job["job_id"]]
    _only_its_submitter_and_an_administrator_change_it(stack, first, second, job)
    absent = {"job_id": "work-item:" + "0" * 64}
    with pytest.raises(AssertionError, match="NOT_FOUND"):
        boot._post_op(first, "ingest.jobs.status", absent)


# spec: ARBORA-OPS-R908.1
@pytest.mark.spec("ARBORA-OPS-R908.1")
def test_a_private_text_is_found_by_its_owner_only() -> None:
    """The way to hand arbora a text: store it as a document, then search."""
    held: dict[str, Any] = {}
    with boot._booted_stack(
        before_serve=held.update, signer_grants=(f"tenant:{boot.TENANT}",)
    ) as stack:
        asyncio.run(_enroll(stack, held["signer_key"]))
        editor = role_rights(list(get_registry()), scope_classes())[EDITOR]
        owner, other = (
            {**stack, "token": held["issuer"].token(person, roles=editor)}
            for person in PEOPLE
        )
        for scope in ("private", "org"):
            row = {
                "type": "Document",
                "title": f"Harbour {scope}",
                "text": f"A walrus{scope} sleeps on the lower rocks around noon.",
                "_shared_scope": scope,
            }
            packed = list(msgpack.packb(row))
            node = {"node_id": f"doc:{scope}", "properties_msgpack": packed}
            boot._post_op_keyed(owner, "eg.graph.CreateNodeIfAbsent", node)
        assert _reads(owner, "private") == (True, True)
        assert _reads(owner, "org") == (True, True)
        assert _reads(other, "org") == (True, True)
        assert _reads(other, "private") == (False, False)


def _reads(caller: dict[str, Any], scope: str) -> tuple[bool, bool]:
    """Whether this caller finds the text by search, and reads it by its id."""
    query = {"query": f"walrus{scope}"}
    found = boot._post_op(caller, "retrieval.search", query)["result"]["value"]["hits"]
    node = {"node_id": f"doc:{scope}"}
    read = boot._post_op(caller, "eg.graph.GetNodeProperties", node)["result"]
    return any(f"walrus{scope}" in hit["text"] for hit in found), bool(read)


# spec: ARBORA-HOST-R047.6
@pytest.mark.spec("ARBORA-HOST-R047.6")
def test_a_person_with_the_basic_role_finds_writes_and_reads() -> None:
    """What the fresh installation proves for its only caller, as a separate person."""
    from fastmcp import Client

    async def over_mcp(stack: dict[str, Any], *calls: tuple[str, dict]) -> list[Any]:
        async with Client(f"{stack['base_url']}/mcp", auth=stack["token"]) as client:
            asked = [await client.call_tool(tool, params) for tool, params in calls]
            return [answer.structured_content for answer in asked]

    held: dict[str, Any] = {}
    with boot._booted_stack(
        before_serve=held.update, signer_grants=(f"tenant:{boot.TENANT}",)
    ) as stack:
        asyncio.run(_enroll(stack, held["signer_key"]))
        rights = role_rights(list(get_registry()), scope_classes())[PERSON]
        ada, bert = (
            {**stack, "token": held["issuer"].token(person, roles=rights)}
            for person in PEOPLE
        )
        note = {"namespace": "first", "key": "note"}
        entry = {**note, "value": {"text": "sent by ada"}}
        found = boot._post_op(ada, "retrieval.search", {"query": "remember a note"})
        assert found["ok"] is True, found
        boot._post_op_keyed(ada, "memory.write", entry)
        assert "sent by ada" in json.dumps(boot._post_op(ada, "memory.read", note))

        entry = {"namespace": "first", "key": "mcp", "value": {"text": "over mcp"}}
        write = {"op": "memory.write", "params": entry, "require_plan": True}
        found, preview = asyncio.run(
            over_mcp(ada, ("find", {"intent": "remember a note"}), ("act", write))
        )
        assert found["ok"] is True, found
        plan = {"plan_ref": preview["meta"]["plan"]["plan_ref"]}
        ask = {"op": "memory.read", "params": {"namespace": "first", "key": "mcp"}}
        written, read = asyncio.run(
            over_mcp(ada, ("act", {**write, **plan}), ("ask", ask))
        )
        assert written["ok"] is True and "over mcp" in json.dumps(read), (written, read)
        # The entry belongs to its writer.
        for own in ({**note}, ask["params"]):
            other = httpx.post(
                f"{bert['base_url']}/api/v1/ops/memory.read",
                json=own,
                headers={"Authorization": f"Bearer {bert['token']}"},
                timeout=30,
            )
            assert "sent by ada" not in other.text and "over mcp" not in other.text
