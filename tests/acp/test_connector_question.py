"""A held connector call, asked about in the coding session (ARBORA-ACP-R001.11.11).

A real engine, a served arbora with sign-in and a real connector. Ann works in her folder.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from tests.acp._folder_person import FolderPerson, ask, open_folder, window
from tests.acp._signed_in_door import ANN, SignedIn, signed_in_door
from tests.acp._steered_coder import person, step
from tests.test_real_boot import CONNECTOR, HEAVY_BOOT_TEST_TIMEOUT_S, PAGE_CLIENT
from tests.test_real_boot_standing_authorization import _audit

pytestmark = [
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.real_boot,
    pytest.mark.spec("ARBORA-ACP-R001.11.11"),
]

#: A program in which Ann works, and in which nobody decides about approvals.
TERMINAL = "boot-terminal"


@pytest.fixture(scope="module")
def door(tmp_path_factory: Any) -> Any:
    with signed_in_door(tmp_path_factory.mktemp("signed-in")) as served:
        yield served


def order(tool: str, **arguments: str) -> str:
    call = {"server": CONNECTOR, "tool": tool, "arguments": arguments}
    return person("send it", step("act", op="fleet.call", params=call))


async def decisions(door: SignedIn, before: int = 0) -> list[str]:
    """What the audit says about each decision since ``before``."""
    records = await _audit(door.stack, "approvals.decide")
    return [record["status"] for record in records[before:]]


async def until(ready: Any) -> None:
    async with asyncio.timeout(90):
        while not ready():
            await asyncio.sleep(0.05)


def waiting(me: FolderPerson) -> list[dict[str, Any]]:
    """The cards that say where the decision is made instead."""
    told = [(card.field_meta or {}).get("arbora") or {} for card in me.cards]
    return [one for one in told if one.get("page")]


async def test_the_answer_here_is_the_decision_and_its_record_is_closed(door, tmp_path):
    me = FolderPerson(tmp_path, "allow_once")
    before = len(await decisions(door))
    async with window(door.url, door.proof(ANN), me) as conn:
        session = await open_folder(conn, tmp_path)
        await ask(conn, session, order("send", to="bob", body="hello-1"))
    [(question, options)] = me.questions
    assert options == ["reject", "allow_once"]
    assert question.raw_input["params"]["arguments"] == {"to": "bob", "body": "hello-1"}
    assert door.left().count("hello-1") == 1
    assert await decisions(door, before) == ["reserved", "ok"]


async def test_a_stop_at_the_moment_of_the_answer_leaves_no_open_record(door, tmp_path):
    """The stop comes with the yes: the decision ends, and the call leaves at most once."""
    for turn in range(3):
        me, body = FolderPerson(tmp_path, "allow_once"), f"stopped-{turn}"
        me.may_answer.clear()
        before = len(await decisions(door))
        async with window(door.url, door.proof(ANN), me) as conn:
            session = await open_folder(conn, tmp_path)
            asked = asyncio.create_task(
                ask(conn, session, order("send", to="bob", body=body))
            )
            await until(me.asked.is_set)
            me.may_answer.set()
            await asyncio.sleep(0.02 * turn)
            await conn.cancel(session)
            assert (await asked).stop_reason in {"cancelled", "end_turn"}
        assert await decisions(door, before) in ([], ["reserved", "ok"])
        assert door.left().count(body) <= 1


async def test_a_program_that_may_not_decide_says_where_and_goes_on(door, tmp_path):
    """The run waits, and it goes on by itself once Ann decided on arbora's page."""
    programs = f'["{PAGE_CLIENT}", "{TERMINAL}"]'
    url = door.stack["second_arbora"](AUTH_PERSON_CLIENTS=programs)
    me = FolderPerson(tmp_path)
    async with window(url, door.proof(ANN, TERMINAL), me) as conn:
        session = await open_folder(conn, tmp_path)
        turn = asyncio.create_task(
            ask(conn, session, order("send", to="bob", body="hello-2"))
        )
        await until(lambda: waiting(me) or turn.done())
        [told] = waiting(me)
        assert me.questions == [] and not turn.done()
        assert "hello-2" not in door.left()
        done = await _decide(url, door, told["approval"])
        assert done.status_code == 200, done.text
        assert (await turn).stop_reason == "end_turn"
    assert door.left().count("hello-2") == 1


async def _decide(url: str, door: SignedIn, approval_id: str) -> Any:
    async with httpx.AsyncClient(
        base_url=url, headers=door.proof(ANN)(), trust_env=False, timeout=60
    ) as page:
        asked = {"approval_id": approval_id}
        shown = await page.post("/api/v1/ops/approvals.get", json=asked)
        digest = shown.json()["result"]["item"]["plan_digest"]
        said = {**asked, "plan_digest": digest, "decision": "approved"}
        return await page.post(
            "/api/v1/ops/approvals.decide",
            json={**said, "reason": "on the page"},
            headers={"Idempotency-Key": approval_id},
        )


async def test_nobody_pays_from_a_coding_session(door, tmp_path):
    """A second person decides about money; here Ann only reads that it waits."""
    me = FolderPerson(tmp_path)
    async with window(door.url, door.proof(ANN), me) as conn:
        session = await open_folder(conn, tmp_path)
        turn = asyncio.create_task(
            ask(conn, session, order("pay_invoice", to="stranger", amount="900 EUR"))
        )
        await until(lambda: waiting(me) or turn.done())
        [told] = waiting(me)
        assert (me.questions, told["reason"]) == ([], "another_approver_exists")
        refused = await _decide(door.url, door, told["approval"])
        assert "another_approver_exists" in refused.text
        await conn.cancel(session)
        await turn
    assert "paid" not in door.left()
