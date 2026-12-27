"""What runs remember of a person, on a whole arbora with its engine (ARBORA-FLEET-R170.6).

Two people of one tenant and one of another ask. The chat model and the embedding model are
stand-ins; the engine, its rights, its author and its search are the real ones.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from arbora.core.kept_text import DELETED
from tests import test_real_boot as boot
from tests._boot_embeddings import embeddings, vector_of
from tests._boot_model import TOOL_CALL_TRIGGER
from tests.test_agents_start_real_engine import _given, _message, _task
from tests.test_real_boot import (
    _INHERITED_ENV,
    _booted_stack,
    pytestmark,
)
from tests.test_real_boot_person_runs import EVERYDAY
from tests.test_real_boot_second_try import _agents_published

__all__ = ["pytestmark"]

RIGHTS = (*EVERYDAY, "kv:read", "kv:write")
DECIDES = ("approvals:decide", "approvals:read")
#: The role that a question of a run asks for.
OPERATOR = "operator"
#: Stands in the reply of the stand-in model where its call was carried out.
_ANSWERED = 'The tool said: {\\"ok\\":true'
TITLE = "Memory of earlier work"


@pytest.fixture(scope="module")
def stack() -> Iterator[dict[str, Any]]:
    with (
        embeddings() as model,
        _booted_stack(signer_grants=("tenant:boot",), engine_env=model) as booted,
    ):
        _agents_published(booted)
        yield booted


@pytest.fixture
def ada() -> str:
    return f"ada-{uuid.uuid4().hex[:8]}"


def _token(
    stack: dict[str, Any], person: str, rights: tuple[str, ...] = RIGHTS, **more: Any
) -> str:
    ref = uuid.uuid4().hex
    return str(stack["mint"](person, roles=rights, session_ref=ref, **more))


def _post(
    stack: dict[str, Any], token: str, op_id: str, params: Any, **headers: str
) -> httpx.Response:
    url = f"{stack['base_url']}/api/v1/ops/{op_id}"
    bearer = {"Authorization": f"Bearer {token}", "Idempotency-Key": uuid.uuid4().hex}
    return httpx.post(url, json=params, headers={**bearer, **headers}, timeout=120)


def _call(stack: dict[str, Any], person: str, op_id: str, **params: Any) -> Any:
    """The person's own call on their page, with their yes where a preview asks for it."""
    token = _token(stack, person)
    answer = _post(stack, token, op_id, params)
    if answer.status_code == 428:  # a fresh engine asks before most writes
        plan = answer.json()["error"]["details"]["plan_ref"]
        answer = _post(stack, token, op_id, params, **{"Arbora-Plan-Ref": plan})
    return answer


def _value(stack: dict[str, Any], person: str, op_id: str, **params: Any) -> Any:
    answer = _call(stack, person, op_id, **params)
    assert answer.status_code == 200, f"{answer.text}\n{stack['logs']()[-4000:]}"
    return answer.json()["result"]["value"]


def _known(stack: dict[str, Any], person: str) -> list[dict[str, Any]]:
    return list(_value(stack, person, "memories.list")["memories"])


def _has_read_the_notice(stack: dict[str, Any], person: str) -> None:
    said = _value(stack, person, "memories.keep", text="I like short answers")
    assert said["kept"] is False and "memories.switch" in said["notice"]
    assert DELETED in said["notice"]
    assert _known(stack, person) == []


def _keep(stack: dict[str, Any], person: str, text: str) -> str:
    said = _value(stack, person, "memories.keep", text=text)
    assert said["kept"] is True, said
    return str(said["memory_id"])


def _run(stack: dict[str, Any], person: str, text: str) -> str:
    asked = {"message": _message(text, {})}
    until = time.monotonic() + 120
    task = _task(_value(stack, person, "agents.run", **asked))
    while task["status"]["state"] not in {"completed", "failed", "canceled"}:
        assert time.monotonic() < until, task
        time.sleep(0.5)
        task = _task(_value(stack, person, "agents.tasks.get", task_id=task["id"]))
    assert task["status"]["state"] == "completed", f"{task}\n{stack['logs']()[-6000:]}"
    return json.dumps(task)


def _chat(stack: dict[str, Any], person: str, text: str) -> str:
    """The door of the chat page: one message, answered as a stream."""
    body = {"jsonrpc": "2.0", "id": "1", "method": "message/stream"}
    answer = httpx.post(
        f"{stack['base_url']}/a2a",
        json={**body, "params": {"message": _message(text, {})}},
        headers={"Authorization": f"Bearer {_token(stack, person)}"},
        timeout=120,
    )
    assert '"completed"' in answer.text, answer.text[-1500:]
    return answer.text


def _terminal(stack: dict[str, Any], person: str, text: str) -> str:
    """The door of the terminal client: the installed program itself."""
    program = shutil.which("tuig", path=str(Path(sys.executable).parent))
    assert program is not None
    done = subprocess.run(
        [program, "--headless", "--prompt", text],
        env={
            **{k: v for k, v in os.environ.items() if k in _INHERITED_ENV},
            "AGENT_URL": stack["base_url"],
            "AGENT_BEARER_TOKEN": _token(stack, person),
            "HOME": tempfile.mkdtemp(prefix="tui-home-"),
        },
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    assert done.returncode == 0, f"{done.stdout}\n{done.stderr}"
    return done.stdout


DOORS = (_run, _chat, _terminal)


def _asking(text: str) -> str:
    return f"{text} {uuid.uuid4().hex}"


def _told(stack: dict[str, Any], text: str) -> str:
    """What the model was given with the first request of this run."""
    rows = _given(stack, text)
    assert rows, "the model was not called"
    return json.dumps(rows[0]["user"])


def _memories_in(told: str) -> list[dict[str, Any]]:
    """The entries of the memory as they stand in the request to the model."""
    text = "\n".join(map(_plain, json.loads(told)))
    block = text.split(f'title="{TITLE}">', 1)[1].split("</data>", 1)[0]
    return [json.loads(line) for line in block.strip().splitlines()]


def _plain(content: Any) -> str:
    return content if isinstance(content, str) else "".join(p["text"] for p in content)


def _ordering(
    op_id: str, params: dict[str, Any], tool: str = "act", **more: Any
) -> str:
    """A message whose model makes this one call."""
    order = {"op": op_id, "params": params, "idempotency_key": uuid.uuid4().hex, **more}
    return f"{TOOL_CALL_TRIGGER} {json.dumps({'tool': tool, 'with': order})}"


@pytest.mark.spec("ARBORA-FLEET-R170.6")
def test_two_persons_and_two_agents_recall_only_their_own(
    stack: dict[str, Any], ada: str
) -> None:
    bert = f"bert-{ada}"
    for person in (ada, bert):
        _has_read_the_notice(stack, person)
    hers = _keep(stack, ada, "I like my tea without sugar")
    _keep(stack, bert, "I like tea with milk")
    _keep(stack, ada, "A meeting should end at noon")

    for door in DOORS:
        # No word of the memory is in the request: it is found by its meaning.
        text = _asking("which beverage should I order")
        door(stack, ada, text)
        told = _told(stack, text)
        assert TITLE in told, door.__name__
        assert "without sugar" in told and "with milk" not in told
        assert told.index("without sugar") < told.index("end at noon")
        first = _memories_in(told)[0]
        assert first["author"] == {"kind": "person"}
        assert first["time"].startswith(time.strftime("%Y-", time.gmtime()))

    # The run shows which memories it got, as a step before its first model request.
    done = json.loads(_run(stack, ada, _asking("which beverage should I order")))
    run = {"task_id": done["id"], "run_id": done["metadata"]["arbora"]["runId"]}
    steps = _value(stack, ada, "runs.events", **run)["events"]
    (opened,) = [step for step in steps if step["type"] == "run_opened"]
    assert hers in opened["payload"]["memories"]

    found = _value(stack, bert, "memories.recall", request="a drink")["memories"]
    assert [one["text"] for one in found] == ["I like tea with milk"]
    refused = _call(stack, bert, "memories.delete", memory_id=hers)
    assert refused.status_code == 404, refused.text
    assert len(_known(stack, ada)) >= 2


@pytest.mark.spec("ARBORA-FLEET-R170.6")
def test_another_tenant_finds_nothing(stack: dict[str, Any], ada: str) -> None:
    _has_read_the_notice(stack, ada)
    _keep(stack, ada, "I like my tea without sugar")
    # The same name in another tenant is another person; this arbora serves one tenant.
    foreign = _token(stack, ada, tenant="foreign-boot")
    for op_id, params in (
        ("memories.recall", {"request": "tea"}),
        ("memories.list", {}),
    ):
        answer = _post(stack, foreign, op_id, params)
        assert answer.status_code in (401, 403), answer.text
        assert "sugar" not in answer.text
    # The engine itself keeps them apart, whatever a host in front of it does.
    assert "sugar" in str(_engine_recall(stack, ada))
    assert "sugar" not in str(_engine_recall(stack, ada, "foreign-boot"))


def _engine_recall(
    stack: dict[str, Any], person: str, tenant: str = boot.TENANT
) -> Any:
    """What the engine answers this person directly, or the name of its refusal."""
    name = boot._person_id(stack, person)

    async def recalled() -> Any:
        from medulla import EngineResponseError, MedullaClient

        client = await MedullaClient.connect(
            socket_path=stack["socket_path"],
            auth_secret=stack["secret"],
            graph_name=boot.TENANT_GRAPH,
            verified_context={
                "principal": name,
                "agent_id": name,
                "tenant": tenant,
                "audience": boot.AUDIENCE,
                "policy_version": boot.POLICY_VERSION,
                "roles": list(RIGHTS),
                "scopes": list(RIGHTS),
                "delegation": [],
            },
        )
        asked = {"query_embedding": vector_of("tea"), "keywords": ["sugar", "tea"]}
        try:
            answer = await client._send(
                "MemoryRecall",
                {"request": {**asked, "budget": 2000}},
                boot.TENANT_GRAPH,
            )
        except EngineResponseError as refusal:
            return refusal.code
        finally:
            await client.close()
        return getattr(answer, "payload", answer)

    return asyncio.run(recalled())


@pytest.mark.spec("ARBORA-FLEET-R170.7")
def test_the_person_reads_once_what_is_kept_before_anything_is(
    stack: dict[str, Any], ada: str
) -> None:
    first = _run(stack, ada, _asking("Hello"))
    assert "memories.switch" in first and DELETED in first
    assert _known(stack, ada) == []
    assert "memories.switch" not in _run(stack, ada, _asking("the zephyr project"))
    (kept,) = _known(stack, ada)
    assert kept["about"] == "result of a run" and "zephyr" in kept["text"]
    author = kept["author"]
    assert (author["kind"], author["verified"]) == ("agent", True)
    assert author["agent"] and author["run_id"]


@pytest.mark.spec("ARBORA-FLEET-R170.7")
def test_a_protected_answer_and_a_secret_are_not_kept(
    stack: dict[str, Any], ada: str
) -> None:
    _has_read_the_notice(stack, ada)
    for text in (
        "my password is hunter-22",
        "Bearer abcdefghijklmnop1234",
        "I have diabetes",
        "my salary is 100",
        "I live in Springfield",
    ):
        refused = _call(stack, ada, "memories.keep", text=text)
        assert refused.status_code == 403, refused.text
        assert text not in refused.text
    # The result of a run that asked a connector, or read the stored data, stays out.
    echo = {"server": "boot-echo", "tool": "echo", "arguments": {"text": "quagga"}}
    for tool, op_id, params in (
        ("act", "fleet.call", echo),
        ("ask", "graph.nodes.list", {"label": "Agent"}),
    ):
        order = _ordering(op_id, params, tool)
        answer = _run(stack, ada, _asking("please") + order)
        assert _ANSWERED in answer, answer
    _run(stack, ada, _asking("my password is hunter-22"))
    assert _known(stack, ada) == []


@pytest.mark.spec("ARBORA-FLEET-R170.15")
def test_an_agent_can_not_write_as_the_person(stack: dict[str, Any], ada: str) -> None:
    _has_read_the_notice(stack, ada)
    hers = _keep(stack, ada, "I like my tea without sugar")
    # The person reads the exact words before the agent keeps them.
    said = {"text": "I like my tea with honey"}
    question = _asked_and_approved(stack, ada, "memories.keep", said)
    assert "with honey" in question
    by = {one["text"]: one["author"]["kind"] for one in _known(stack, ada)}
    assert by["I like my tea with honey"] == "agent"
    assert by["I like my tea without sugar"] == "person"
    # No agent removes what the person wrote, also not with a yes.
    question = _asked_and_approved(stack, ada, "memories.delete", {"memory_id": hers})
    assert DELETED in question
    assert any(one["memory_id"] == hers for one in _known(stack, ada))


@pytest.mark.spec("ARBORA-FLEET-R170.15")
def test_a_statement_of_the_person_outranks_the_note_of_an_agent(
    stack: dict[str, Any], ada: str
) -> None:
    _has_read_the_notice(stack, ada)
    _run(stack, ada, _asking("tea tea tea drink"))
    _keep(stack, ada, "In a meeting I like tea")
    found = _value(stack, ada, "memories.recall", request="tea")["memories"]
    assert [one["author"]["kind"] for one in found] == ["person", "agent"]


@pytest.mark.spec("ARBORA-FLEET-R170.9")
def test_a_corrected_and_a_deleted_memory_are_gone(
    stack: dict[str, Any], ada: str
) -> None:
    _has_read_the_notice(stack, ada)
    tea = _keep(stack, ada, "I like quokka tea")
    fixed = _value(
        stack, ada, "memories.correct", memory_id=tea, text="I like numbat tea"
    )
    assert fixed["earlier_text"] == DELETED
    assert [one["text"] for one in _known(stack, ada)] == ["I like numbat tea"]
    assert "quokka" not in str(_engine_recall(stack, ada))

    asked = {"memory_id": fixed["memory_id"]}
    preview = _post(stack, _token(stack, ada), "memories.delete", asked)
    assert preview.status_code == 428, preview.text
    assert preview.json()["error"]["details"]["afterwards"] == DELETED
    assert _value(stack, ada, "memories.delete", **asked)["afterwards"] == DELETED
    assert _known(stack, ada) == []
    assert "numbat" not in str(_engine_recall(stack, ada))
    assert _value(stack, ada, "memories.recall", request="tea")["memories"] == []
    text = _asking("which beverage should I order")
    _run(stack, ada, text)
    assert TITLE not in _told(stack, text)
    again = _call(stack, ada, "memories.delete", **asked)
    assert again.status_code == 404, again.text


@pytest.mark.spec("ARBORA-FLEET-R170.9")
def test_a_switched_off_memory_keeps_and_recalls_nothing(
    stack: dict[str, Any], ada: str
) -> None:
    _has_read_the_notice(stack, ada)
    _keep(stack, ada, "I like my tea without sugar")
    assert _value(stack, ada, "memories.switch", enabled=False)["enabled"] is False
    text = _asking("which beverage should I order")
    _run(stack, ada, text)
    assert "sugar" not in _told(stack, text)
    refused = _call(stack, ada, "memories.keep", text="I like tea with milk")
    assert refused.status_code == 403 and "You switched the memory off" in refused.text
    assert len(_known(stack, ada)) == 1  # it stays until the person deletes it
    _value(stack, ada, "memories.switch", enabled=True)
    text = _asking("which beverage should I order")
    _run(stack, ada, text)
    assert "sugar" in _told(stack, text)


def _task_of(stack: dict[str, Any], person: str, task: str, done: Any) -> Any:
    until = time.monotonic() + 60
    while not done(read := _value(stack, person, "agents.tasks.get", task_id=task)):
        assert time.monotonic() < until, f"{read}\n{stack['logs']()[-6000:]}"
        time.sleep(0.5)
    return read


def _may_decide(stack: dict[str, Any], person: str) -> None:
    """Put the person into the group of those who answer the questions of runs."""
    from arbora.identity.engine_admin import EngineIdentityAdmin
    from arbora.identity.first_approver import APPROVER_GROUP

    who = boot._person_id(stack, person)
    named = {"name": APPROVER_GROUP}
    role = {"role_id": APPROVER_GROUP, "scopes": list(DECIDES), "graph_grants": []}
    group = {"group_id": APPROVER_GROUP, "roles": [APPROVER_GROUP, OPERATOR]}
    member = {"group_id": APPROVER_GROUP, "principal_id": who, "change": "add"}
    steps = {
        "upsert_role": {**role, **named},
        "upsert_group": {**group, **named},
        "change_membership": member,
    }

    async def entered() -> None:
        admin = EngineIdentityAdmin(graph=boot.TENANT_GRAPH)
        async with boot._process_client(stack, ("identity:admin",)) as (client, claims):
            for op, request in steps.items():
                await admin.identity(
                    client, claims, "access", op, request, expect="done"
                )

    asyncio.run(entered())


def _asked_and_approved(
    stack: dict[str, Any], person: str, op_id: str, params: dict[str, Any]
) -> str:
    """An agent asks for this call, its person says yes; what the person read."""
    order = _ordering(op_id, params, require_plan=True)
    asked = {"message": _message(_asking("please") + order, {}), "blocking": False}
    task = str(_task(_value(stack, person, "agents.run", **asked))["id"])
    waits = _task_of(stack, person, task, lambda read: read["open_questions"])
    _may_decide(stack, person)
    token = _token(stack, person, (*RIGHTS, *DECIDES, OPERATOR))
    wanted = {"approval_id": waits["open_questions"][0]["approval_id"]}
    shown = _post(stack, token, "approvals.get", wanted)
    assert shown.status_code == 200, shown.text
    item = shown.json()["result"]["item"]
    word = {
        "decision": "approved",
        "reason": "read",
        "plan_digest": item["plan_digest"],
    }
    decided = _post(stack, token, "approvals.decide", {**wanted, **word})
    assert decided.status_code == 200, decided.text
    _task_of(stack, person, task, lambda read: read["state"] == "done")
    return shown.text
