"""Provisioning sends the engine's own request shapes for the tenant graph (ARBORA-HOST-R045)."""

from __future__ import annotations

from typing import Any

import pytest
from medulla import EngineResponseError

from arbora.semantic_content import ImportTerms, PackHeadMoved
from arbora.semantic_provisioning import (
    TENANT_GRAPH_TYPE,
    SemanticProvisioningError,
    _ImportResultRecorder,
    ensure_tenant_graph,
    session_graph_type,
)
from tests import engine_wire


@pytest.mark.spec("ARBORA-HOST-R045")
async def test_the_tenant_graph_is_created_with_a_graph_type_the_engine_serves() -> (
    None
):
    from medulla.generated import models

    assert TENANT_GRAPH_TYPE == models.GraphType.TENANT.value
    assert session_graph_type("graph:tenant-one") == TENANT_GRAPH_TYPE
    assert session_graph_type("__commons__") == models.GraphType.COMMONS.value
    created: list[dict[str, object]] = []

    def create(params: dict[str, object]) -> None:
        created.append(params)

    client = engine_wire.WireClient(
        {"ListGraphs": lambda _p: [], "CreateGraph": create}
    )
    assert await ensure_tenant_graph(client, "graph:tenant-one") is True
    assert created == [
        {"graph_name": "graph:tenant-one", "graph_type": TENANT_GRAPH_TYPE}
    ]


def _listing(kind: str) -> dict[str, object]:
    return {
        "name": "graph:tenant-one",
        "type": kind,
        "valid": True,
        "index_manifests": [],
    }


# spec: ARBORA-HOST-R045
@pytest.mark.spec("ARBORA-HOST-R045")
async def test_an_existing_graph_of_another_type_stops_the_start() -> None:
    """The engine would refuse each person of the tenant there, without the reason."""
    old = engine_wire.WireClient({"ListGraphs": lambda _p: [_listing("Team")]})
    with pytest.raises(SemanticProvisioningError, match="'Team'.*'Tenant'"):
        await ensure_tenant_graph(old, "graph:tenant-one")

    right = engine_wire.WireClient({"ListGraphs": lambda _p: [_listing("Tenant")]})
    assert await ensure_tenant_graph(right, "graph:tenant-one") is False


class _Contested:
    """An engine client whose first writes lose to another writer."""

    def __init__(self, *codes: str) -> None:
        self.codes = list(codes)
        self.sent: list[tuple[str, str]] = []

    async def _send(
        self, method: str, _params: Any, *, idempotency_key: str
    ) -> dict[str, str]:
        self.sent.append((method, idempotency_key))
        if self.codes:
            raise EngineResponseError(self.codes.pop(0))
        return {"written": method}


@pytest.mark.spec("ARBORA-FLEET-R041.17.8")
@pytest.mark.parametrize("method", ["BlobBegin", "ConnectorPack"])
async def test_a_write_that_lost_to_another_writer_is_sent_again(method: str) -> None:
    params = {"op": {"op": "import", "request": {}}}
    engine = _Contested("WRITE_CONFLICT", "WRITE_CONFLICT")
    answer = await _ImportResultRecorder(engine)._send(
        method, params, idempotency_key="k"
    )
    assert answer == {"written": method}
    # The same request, so an answer that was only lost is found and not repeated.
    assert engine.sent == [(method, "k")] * 3


@pytest.mark.spec("ARBORA-FLEET-R041.17.8")
@pytest.mark.parametrize(
    ("code", "sent"),
    [("PACK_HEAD_CONFLICT", 1), ("INTERNAL", 1), ("WRITE_CONFLICT", 3)],
)
async def test_no_other_refusal_is_sent_again_and_a_conflict_not_for_ever(
    code: str, sent: int
) -> None:
    engine = _Contested(*[code] * 9)
    with pytest.raises(EngineResponseError, match=code):
        await _ImportResultRecorder(engine)._send("BlobBegin", {}, idempotency_key="k")
    assert len(engine.sent) == sent


@pytest.mark.spec("ARBORA-FLEET-R041.17.8")
@pytest.mark.parametrize("judged", [None, (3, "sha256:a")])
async def test_an_import_replaces_only_the_head_that_was_judged(judged: Any) -> None:
    def request(head: Any) -> dict[str, Any]:
        named = {} if head is None else {"expected_head": head}
        return {"op": {"op": "import", "request": named}}

    engine = _Contested()
    recorder = _ImportResultRecorder(engine, ImportTerms(head=judged))
    moved = {"binding_revision": 4, "pack_digest": "sha256:a"}
    with pytest.raises(PackHeadMoved):
        await recorder._send("ConnectorPack", request(moved), idempotency_key="k")
    assert not engine.sent
    same = judged and {"binding_revision": 3, "pack_digest": "sha256:a"}
    await _ImportResultRecorder(engine, ImportTerms(head=judged))._send(
        "ConnectorPack", request(same), idempotency_key="k"
    )
    assert len(engine.sent) == 1
