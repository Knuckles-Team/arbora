"""The engine host checkpoint port: save, restore, fence and isolation."""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import replace
from types import MappingProxyType, SimpleNamespace
from typing import Any

import pytest

from arbora.a2a.checkpoint import (
    CheckpointUnavailable,
    EngineHostCheckpoint,
    checkpoint_store,
)
from arbora.a2a.run_worker import RunWorkerRefused
from arbora.agent_runs import NativeRunContext
from arbora.core.call_secrets import MASK, call_secrets, hidden
from tests.test_native_run_scope import scope


def owner(tenant: str = "tenant:one", run_id: str = "run:one") -> NativeRunContext:
    return NativeRunContext(
        run_id,
        "task:one",
        "context:one",
        "work:one",
        SimpleNamespace(tenant=tenant),  # type: ignore[arg-type]
        MappingProxyType(
            {"lease_holder_ref": "worker:one", "lease_epoch": 3, "fencing_token": 7}
        ),
        "control",
    )


class Engine:
    """The engine's checkpoint rows: owner-bound, revision compare-and-set."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], dict[str, Any]] = {}
        self.sent: list[tuple[str, dict[str, Any]]] = []
        self.down = False

    async def _send(
        self, method: str, params: dict[str, Any], graph: str | None, **_: Any
    ) -> Any:
        self.sent.append((method, params))
        if self.down:
            raise ConnectionError("engine unreachable")
        request = params["request"]
        key = (request["tenant"], request["run_id"])
        row = self.rows.get(key)
        if method == "GetRunCheckpoint":
            if row is None:
                return None
            return {
                "content": row["content"],
                "context_id": request["context_id"],
                "long_term": [],
                "short_term": [],
                "payload_digest": row["digest"],
                "revision": row["revision"],
                "work_item": None,
            }
        current = row["revision"] if row else None
        if request["expected_revision"] != current:
            raise RuntimeError("CONFLICT")
        snapshot = request["snapshot"]
        # The engine keeps one JSON object and nothing else.
        assert isinstance(json.loads(snapshot["content"]), dict)
        revision = 0 if current is None else current + 1
        self.rows[key] = {
            "content": snapshot["content"],
            "digest": snapshot["payload_digest"],
            "revision": revision,
        }
        return {
            "changed_work_item_ids": [request["work_item_id"]],
            "context_id": request["context_id"],
            "payload_digest": snapshot["payload_digest"],
            "replayed": False,
            "revision": revision,
            "run_id": request["run_id"],
            "work_item_id": request["work_item_id"],
        }


@pytest.fixture(autouse=True)
def lenient_decode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Decode the doubles' answers without the engine's full work-item view."""
    import medulla.generated.coordination as coordination

    def get(result: Any) -> Any:
        payload = result.payload if hasattr(result, "payload") else result
        return None if payload is None else SimpleNamespace(**payload)

    monkeypatch.setattr(coordination, "decode_get_run_checkpoint", get)


def test_checkpoint_saves_restores_and_resumes_after_a_new_port() -> None:
    engine = Engine()
    first = EngineHostCheckpoint(engine, owner())

    async def run() -> None:
        assert await first.restore() is None
        await first.save('{"step":1}')
        await first.save('{"step":2}')
        # A restarted host builds a new port for the same run and resumes.
        second = EngineHostCheckpoint(engine, owner())
        assert await second.restore() == '{"step":2}'
        await second.save('{"step":3}')
        assert await EngineHostCheckpoint(engine, owner()).restore() == '{"step":3}'
        # Another tenant or run reads as absent.
        assert await EngineHostCheckpoint(engine, owner("tenant:two")).restore() is None
        assert (
            await EngineHostCheckpoint(engine, owner(run_id="run:two")).restore()
            is None
        )

    asyncio.run(run())
    publishes = [p["request"] for m, p in engine.sent if m == "PublishRunCheckpoint"]
    assert [p["expected_revision"] for p in publishes] == [None, 0, 1]
    assert all(
        p["fencing_token"] == 7
        and p["lease_epoch"] == 3
        and p["worker_id"] == "worker:one"
        for p in publishes
    )


def test_a_stale_writer_conflicts_and_a_bad_digest_or_engine_refuses() -> None:
    engine = Engine()

    async def run() -> None:
        one = EngineHostCheckpoint(engine, owner())
        two = EngineHostCheckpoint(engine, owner())
        await one.restore()
        await two.restore()
        await one.save("{}")
        with pytest.raises(CheckpointUnavailable):
            await two.save("{}")  # its expected revision is stale
        engine.rows[("tenant:one", "run:one")]["digest"] = "0" * 64
        with pytest.raises(CheckpointUnavailable):
            await EngineHostCheckpoint(engine, owner()).restore()
        engine.down = True
        with pytest.raises(CheckpointUnavailable):
            await EngineHostCheckpoint(engine, owner()).restore()

    asyncio.run(run())
    assert hashlib.sha256(b"a").hexdigest() != "0" * 64


def test_store_binds_nothing_outside_a_native_run_scope() -> None:
    bind = checkpoint_store(lambda: None)

    async def run() -> Any:
        async with bind(SimpleNamespace(run_id="run:one", metadata={}), None) as port:
            return port

    assert asyncio.run(run()) is None


@pytest.mark.spec("ARBORA-A2A-R001.2.2")
@pytest.mark.parametrize(("client", "kept"), [(None, True), (object(), False)])
def test_a_run_in_the_folder_of_a_person_keeps_no_checkpoint(
    client: object | None, kept: bool
) -> None:
    clients = SimpleNamespace(for_graph=lambda _: SimpleNamespace(async_client=None))
    bind = checkpoint_store(lambda: SimpleNamespace(graph_compute=clients))
    plan = SimpleNamespace(client_transport=client)

    async def run() -> Any:
        request = SimpleNamespace(run_id="run", metadata={})
        with scope(owner_graph="control"):
            async with bind(request, plan) as port:
                return port

    assert (asyncio.run(run()) is not None) is kept


HIDDEN = ("copper lantern", 'say "blue" \\ now', "Tür über Straße")


@pytest.mark.spec("ARBORA-A2A-R022.5.2")
def test_a_run_that_goes_on_hides_what_it_had_to_hide_before() -> None:
    engine = Engine()
    # As the harness keeps it: texts in JSON, and a call of a program in JSON inside it.
    inner = json.dumps({"code": f"open {HIDDEN[1]}"})
    said = json.dumps({"said": [*HIDDEN[::2], "again copper lantern"], "call": inner})

    async def before() -> None:
        with call_secrets() as secrets:
            secrets.learn([*HIDDEN, "never in the conversation"])
            await EngineHostCheckpoint(engine, owner()).save(said)
        [row] = engine.rows.values()
        # The record holds each text as often as the conversation, and no other text.
        for text in HIDDEN:
            assert row["content"].count(text) == said.count(text)
        assert said in row["content"]
        assert "never in the conversation" not in row["content"]

    async def after() -> None:
        with call_secrets() as secrets:
            secrets.learn(["known before"])
            # The model needs the text itself; nobody else reads it.
            assert await EngineHostCheckpoint(engine, owner()).restore() == said
            for text in (*HIDDEN, "known before"):
                assert hidden(f"It is {text}.") == f"It is {MASK}."
        with call_secrets():
            # A run of somebody else learns nothing of it.
            other = EngineHostCheckpoint(engine, owner("tenant:two"))
            assert await other.restore() is None
            assert hidden(HIDDEN[0]) == HIDDEN[0]

    asyncio.run(before())
    asyncio.run(after())


@pytest.mark.spec("ARBORA-A2A-R022.5.2")
def test_a_run_with_too_many_secrets_still_shows_nothing_when_it_goes_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = Engine()
    monkeypatch.setattr("arbora.core.call_secrets._MOST", 1)

    async def run() -> None:
        with call_secrets() as secrets:
            secrets.learn(["copper lantern", "velvet harbour"])
            await EngineHostCheckpoint(engine, owner()).save("{}")
        with call_secrets():
            await EngineHostCheckpoint(engine, owner()).restore()
            await EngineHostCheckpoint(engine, owner()).save("{}")
        with call_secrets():
            await EngineHostCheckpoint(engine, owner()).restore()
            assert hidden("any text") == MASK

    asyncio.run(run())


SAID = '{"a":"copper lantern"}'


def _kept(said: str = SAID, between: str = ',"conversation":', **changed: Any) -> str:
    digest = hashlib.sha256(SAID.encode()).hexdigest()
    head = {"digest": digest, "places": [[6, 14, 0]], "too_many": False} | changed
    return f'{{"hidden":{json.dumps(head)}{between}{said}}}'


@pytest.mark.spec("ARBORA-A2A-R022.5.2")
@pytest.mark.parametrize(
    "kept",
    [
        SAID,
        f'{{"conversation":{SAID}}}',
        f'{{"hidden":[],"conversation":{SAID}}}',
        _kept(said='{"a":"copper"}'),
        _kept(said='{"a":"velvet lantern"}'),
        _kept(between=',"other":'),
        _kept(places=[[6, 99, 0]]),
        _kept(places=[[-1, 3, 0]]),
        _kept(places=[[6, 14, 9]]),
        _kept(places=[["6", 14, 0]]),
        _kept(places=None),
        _kept(too_many=None),
    ],
)
def test_places_that_do_not_fit_end_the_run_by_name(
    kept: str, caplog: pytest.LogCaptureFixture
) -> None:
    engine = Engine()

    async def run() -> None:
        await EngineHostCheckpoint(engine, owner()).save("{}")
        digest = hashlib.sha256(kept.encode()).hexdigest()
        engine.rows[("tenant:one", "run:one")] |= {"content": kept, "digest": digest}
        with pytest.raises(CheckpointUnavailable, match="do not fit") as ended:
            await EngineHostCheckpoint(engine, owner()).restore()
        assert "lantern" not in str(ended.value)

    asyncio.run(run())
    assert "lantern" not in caplog.text


def test_the_places_of_the_test_fit() -> None:
    engine = Engine()

    async def run() -> None:
        kept = _kept()
        await EngineHostCheckpoint(engine, owner()).save("{}")
        digest = hashlib.sha256(kept.encode()).hexdigest()
        engine.rows[("tenant:one", "run:one")] |= {"content": kept, "digest": digest}
        with call_secrets():
            await EngineHostCheckpoint(engine, owner()).restore()
            assert hidden("copper lantern") == MASK

    asyncio.run(run())


@pytest.mark.spec("ARBORA-A2A-R001.2")
def test_the_checkpoint_of_a_person_goes_out_by_the_worker_that_holds_the_run() -> None:
    mine, process = Engine(), Engine()
    lost = False

    async def record(send: Any, request: Any) -> Any:
        if lost:
            raise RunWorkerRefused("RUN_TAKEN_OVER")
        return await send(process, {"request": request}, "control")

    held = replace(owner(), worker=SimpleNamespace(record=record))
    port = EngineHostCheckpoint(mine, held)
    asyncio.run(port.save('{"step":1}'))
    assert [method for method, _ in process.sent] == ["PublishRunCheckpoint"]
    # The person reads the own run, and writes nothing.
    assert [method for method, _ in mine.sent] == ["GetRunCheckpoint"]
    lost = True
    with pytest.raises(RunWorkerRefused, match="RUN_TAKEN_OVER"):
        asyncio.run(port.save('{"step":2}'))
