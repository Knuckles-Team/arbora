"""Code explanation reads (ARBORA-OPS-R986)."""

from __future__ import annotations

from typing import Any

import pytest
from medulla import EngineResponseError

from arbora.api.errors import EngineRefusal
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import code_explanations as ce
from arbora.api.ops.registry_factory import get_registry
from tests.api._lane_double import EngineDouble, context

OPS = {op.id: op for op in ce.operations()}
EXPLANATION = {
    "query_digest": "q1",
    "repository_revision": "r1",
    "steps": [
        {
            "step_index": 0,
            "title": "entry",
            "source_span": {
                "file_ref": "a.py",
                "start_line": 1,
                "end_line": 4,
                "source_revision": "r1",
            },
        },
        {"step_index": 1, "title": "hidden", "source_span": "denied"},
    ],
    "artifact": {"artifact_ref": "blob:1", "digest": "d", "manifest": {}},
    "note_sequence": {"first": 1, "last": 2},
}
NOTES = {
    "notes": [
        {"sequence": 1, "correction_of": None, "text": "ran", "provenance_ref": "p1"},
        {"sequence": 2, "correction_of": 1, "text": "fixed", "provenance_ref": "p2"},
    ],
    "next_sequence": None,
}


def _serves(monkeypatch: pytest.MonkeyPatch) -> None:
    import medulla.generated as generated

    monkeypatch.setattr(
        generated,
        "METHOD_IDS",
        frozenset(generated.METHOD_IDS) | {ce.READ_METHOD, ce.NOTES_METHOD},
    )

    async def send(client: Any, method: str, params: Any, graph: str, **kw: Any):
        return await client._send(method, params, graph, **kw)

    monkeypatch.setattr(generated, "send_by_id", send)


@pytest.mark.spec("ARBORA-OPS-R986")
@pytest.mark.asyncio
async def test_explanation_and_notes_forward_engine_reads_and_refuse_stale_revisions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert all(op.scopes == {"kg:read"} for op in OPS.values())
    assert {op.id for op in get_registry()} >= set(OPS)
    pinned = EngineDouble(CodeExplanationRead=EXPLANATION)
    ask = {"query_digest": "q1", "repository_revision": "r1"}
    with pytest.raises(OperationRefused) as lacking:
        await ce.handle_code_explanations_get(
            context(pinned, monkeypatch), ask, OPS["code.explanations.get"]
        )
    assert lacking.value.code == "UNAVAILABLE" and pinned.sent == []
    _serves(monkeypatch)
    client = EngineDouble(CodeExplanationRead=EXPLANATION, CodeExplanationNotes=NOTES)
    ctx = context(client, monkeypatch)
    got = await ce.handle_code_explanations_get(ctx, ask, OPS["code.explanations.get"])
    assert got["value"] == EXPLANATION  # the denied step reads denied
    assert client.sent[0][1] == {"request": ask}
    notes = await ce.handle_code_explanations_notes(
        ctx,
        {"query_digest": "q1", "after_sequence": 0, "limit": 100},
        OPS["code.explanations.notes"],
    )
    assert [n["sequence"] for n in notes["value"]["notes"]] == [1, 2]
    # A mismatch with the stored explanation is STALE_REVISION; no body returns.
    with pytest.raises(OperationRefused) as stale:
        await ce.handle_code_explanations_get(
            ctx,
            {"query_digest": "q1", "repository_revision": "r2"},
            OPS["code.explanations.get"],
        )
    assert stale.value.code == "STALE_REVISION"
    # The engine's own refusal keeps its code.
    refusing = EngineDouble(
        CodeExplanationRead=EngineResponseError("STALE_REVISION", "x")
    )
    with pytest.raises(EngineRefusal):
        await ce.handle_code_explanations_get(
            context(refusing, monkeypatch), ask, OPS["code.explanations.get"]
        )
    # Out-of-order or malformed engine answers are UNAVAILABLE, never repaired.
    swapped = {**NOTES, "notes": list(reversed(NOTES["notes"]))}
    for bad in (swapped, {"notes": "x"}):
        with pytest.raises(OperationRefused) as refused:
            await ce.handle_code_explanations_notes(
                context(EngineDouble(CodeExplanationNotes=bad), monkeypatch),
                {"query_digest": "q1", "after_sequence": 0, "limit": 100},
                OPS["code.explanations.notes"],
            )
        assert refused.value.code == "UNAVAILABLE"
