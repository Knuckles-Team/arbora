"""A person chooses the model of a turn, on a real engine and a served arbora."""

from __future__ import annotations

from typing import Any

import acp
import pytest

from tests.acp._folder_person import FolderPerson, open_folder, window
from tests.acp._signed_in_door import ANN, BOB, SignedIn, signed_in_door
from tests.acp._steered_coder import person
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S
from tests.test_real_boot_governance import Door

pytestmark = [
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.real_boot,
    pytest.mark.spec("ARBORA-A2A-R016.6"),
    pytest.mark.spec("ARBORA-OPS-R878"),
]

_OTHERS = (
    {"id": "second", "model": "second-at-the-server", "name": "The second"},
    {"id": "hers", "model": "hers-at-the-server", "readers": ["usr:person-0"]},
)


@pytest.fixture(scope="module")
def door(tmp_path_factory: Any) -> Any:
    root = tmp_path_factory.mktemp("models")
    with signed_in_door(root, _OTHERS) as served:
        yield served


def _as(door: SignedIn, who: str) -> Door:
    return Door(door.stack, lambda: door.token(who))


def _listed(door: SignedIn, who: str) -> list[str]:
    answer = _as(door, who).answer("models.list", {})
    return [one["id"] for one in answer["value"]["models"]]


async def _asked(conn: Any, session: str, **chosen: str) -> Any:
    said = [acp.text_block(person("hello"))]
    return await conn.prompt(session_id=session, prompt=said, arbora=chosen)


def _used(door: SignedIn) -> set[str]:
    used = {str(request["model"]) for request in door.model.seen}
    door.model.seen.clear()
    return used


def _newest(door: SignedIn, who: str) -> dict[str, Any]:
    tasks = _as(door, who).answer("agents.tasks.list", {})["value"]["items"]
    return dict(max(tasks, key=lambda one: one["updated_at_ms"] or 0))


async def _back(conn: Any, folder: Any, session: str) -> Any:
    take = {"take": True}
    return await conn.load_session(cwd=str(folder), session_id=session, arbora=take)


async def _model_of(door: SignedIn, folder: Any, session: str) -> Any:
    """The model that another window learns when it opens the conversation."""
    async with window(door.url, door.proof(ANN), FolderPerson(folder)) as other:
        loaded = await _back(other, folder, session)
    return loaded.field_meta["arbora"].get("model")


async def test_the_turn_works_with_the_chosen_model_and_the_next_with_the_default(
    door, tmp_path
) -> None:
    assert _listed(door, ANN) == ["boot-model", "hers", "second"]
    async with window(door.url, door.proof(ANN), FolderPerson(tmp_path)) as conn:
        session = await open_folder(conn, tmp_path)
        door.model.seen.clear()
        await _asked(conn, session, model="hers")
        assert _used(door) == {"hers-at-the-server"}
        assert _newest(door, ANN)["model"] == "hers"
        assert await _model_of(door, tmp_path, session) == "hers"
        await _back(conn, tmp_path, session)
        await _asked(conn, session)
        assert _used(door) == {"boot-model"}
        assert _newest(door, ANN)["model"] is None
        assert await _model_of(door, tmp_path, session) is None


async def test_a_model_of_somebody_else_is_refused_with_the_own_list(
    door, tmp_path
) -> None:
    assert _listed(door, BOB) == ["boot-model", "second"]
    async with window(door.url, door.proof(BOB), FolderPerson(tmp_path)) as conn:
        session = await open_folder(conn, tmp_path)
        door.model.seen.clear()
        for name in ("hers", "no-such-model"):
            with pytest.raises(acp.RequestError) as refused:
                await _asked(conn, session, model=name)
            assert refused.value.data == {
                "reason": "model_not_available",
                "allowed": ["boot-model", "second"],
            }
        assert _used(door) == set()
        await _asked(conn, session, model="second")
        assert _used(door) == {"second-at-the-server"}
