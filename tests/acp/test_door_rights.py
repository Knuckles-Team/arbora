"""Who can start, see and hold a session, through the served route (ARBORA-ACP-R001.11).

Ann and Bob sign in to the same arbora. Each has a folder on a machine of their own.
"""

from __future__ import annotations

import asyncio
from typing import Any

import acp
import pytest

from tests.acp._folder_person import FolderPerson, ask, open_folder, window
from tests.acp._signed_in_door import ANN, BOB, signed_in_door
from tests.acp._steered_coder import person, step
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S

pytestmark = [
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.real_boot,
]


@pytest.fixture(scope="module")
def door(tmp_path_factory: Any) -> Any:
    with signed_in_door(tmp_path_factory.mktemp("signed-in")) as served:
        yield served


def _reason(refused: Any) -> str:
    return str(refused.value.data["reason"])


@pytest.mark.spec("ARBORA-ACP-R001.11.5")
async def test_nobody_sees_loads_answers_or_holds_the_session_of_somebody_else(
    door, tmp_path
):
    ann, bob = FolderPerson(tmp_path, "allow_once"), FolderPerson(tmp_path)
    ann.may_answer.clear()
    folder = str(tmp_path)
    text = person("the plan of ann", step("run_command", command="touch", args=["a"]))
    async with (
        window(door.url, door.proof(ANN), ann) as hers,
        window(door.url, door.proof(BOB), bob) as his,
    ):
        session = await open_folder(hers, tmp_path)
        turn = asyncio.create_task(ask(hers, session, text))
        await asyncio.wait_for(ann.asked.wait(), 60)
        assert (await his.list_sessions()).sessions == []
        take = {"arbora": {"take": True}}
        for call in (
            his.load_session(cwd=folder, session_id=session),
            his.load_session(cwd=folder, session_id=session, **take),
            ask(his, session, "yes"),
            his.ext_method("session/standing", {"sessionId": session}),
            his.ext_method("session/withdraw", {"sessionId": session}),
            his.ext_method("session/delete", {"sessionId": session}),
        ):
            with pytest.raises(acp.RequestError) as refused:
                await call
            assert "ann" not in str(refused.value.data)
        # A stop of a session that he does not have has no answer and no effect.
        await his.cancel(session)
        assert bob.questions == [] and bob.updates == [] and not turn.done()
        ann.may_answer.set()
        assert (await turn).stop_reason == "end_turn"
        assert (tmp_path / "a").exists() and bob.ran == {}
        [listed] = (await hers.list_sessions(cwd=folder)).sessions
        assert listed.session_id == session


async def _take(window: Any, folder: str, session: str) -> None:
    """Take the session over; the other process hears of the stop within its renewal."""
    until, take = asyncio.get_running_loop().time() + 90, {"take": True}
    while asyncio.get_running_loop().time() < until:
        try:
            await window.load_session(cwd=folder, session_id=session, arbora=take)
            return
        except acp.RequestError as refused:
            assert refused.data == {"reason": "session_is_ending"}
    raise AssertionError("the run in the other process did not end")


@pytest.mark.spec("ARBORA-ACP-R001.11.6")
async def test_another_process_refuses_a_session_whose_run_works(door, tmp_path):
    """The holder table is one per process; the engine knows the run in both."""
    first, second = FolderPerson(tmp_path, "allow_once"), FolderPerson(tmp_path)
    first.may_answer.clear()
    folder, other = str(tmp_path), door.stack["second_arbora"]()
    text = person("once", step("run_command", command="touch", args=["made"]))
    async with (
        window(door.url, door.proof(ANN), first) as one,
        window(other, door.proof(ANN), second) as two,
    ):
        session = await open_folder(one, tmp_path)
        turn = asyncio.create_task(ask(one, session, text))
        await asyncio.wait_for(first.asked.wait(), 60)
        with pytest.raises(acp.RequestError) as refused:
            await two.load_session(cwd=folder, session_id=session)
        assert _reason(refused) == "session_open_elsewhere"
        # The person takes it: the run ends there, and nothing of it is done twice.
        await _take(two, folder, session)
        first.may_answer.set()
        await asyncio.wait({turn}, timeout=30)
        assert turn.done() and first.ran == second.ran == {}
        assert (await ask(two, session, person("go on"))).stop_reason == "end_turn"


@pytest.mark.spec("ARBORA-ACP-R001.11.2")
async def test_only_the_named_groups_work_in_their_folders(door, tmp_path):
    other = door.stack["second_arbora"](ACP_CLIENT_FOLDER_GROUPS='["coders"]')
    async with window(other, door.proof(BOB), FolderPerson(tmp_path)) as conn:
        with pytest.raises(acp.RequestError) as refused:
            await open_folder(conn, tmp_path)
    assert refused.value.data == {
        "reason": "not_in_group",
        "setting": "ACP_CLIENT_FOLDER_GROUPS",
    }


@pytest.mark.spec("ARBORA-ACP-R001.11.10")
async def test_the_switch_ends_the_door_for_everybody(door, tmp_path):
    other = door.stack["second_arbora"](ACP_CLIENT_FOLDERS="false")
    async with window(other, door.proof(ANN), FolderPerson(tmp_path)) as conn:
        with pytest.raises(acp.RequestError) as refused:
            await open_folder(conn, tmp_path)
    assert refused.value.data == {
        "reason": "client_folders_off",
        "setting": "ACP_CLIENT_FOLDERS",
    }


@pytest.mark.spec("ARBORA-ACP-R001.11.10")
async def test_without_a_token_there_is_no_connection(door):
    import httpx

    async with httpx.AsyncClient(base_url=door.url, trust_env=False) as http:
        for proof in ({}, {"Authorization": "Bearer wrong"}):
            answer = await http.post("/api/acp/connections", headers=proof)
            assert answer.status_code == 401
