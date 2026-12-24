"""Code explanation reads forward the engine and refuse stale revisions (ARBORA-OPS-R986)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.errors import EngineRefusal
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import code_explanations

OPS = {op.id: op for op in code_explanations.operations()}
SPAN = {"file_ref": "f1", "start_line": 3, "end_line": 9, "source_revision": "r1"}
EXPLANATION = {
    "query_digest": "q1",
    "repository_revision": "r1",
    "steps": [
        {"step_index": 0, "title": "entry", "source_span": SPAN},
        {"step_index": 1, "title": "hidden", "source_span": "denied"},
    ],
    "artifact": {"artifact_ref": "blob:1", "digest": "d1", "manifest": {"files": []}},
    "note_sequence": {"first": 1, "last": 3},
}
NOTES = {
    "notes": [
        {"sequence": 2, "correction_of": 1, "text": "fixed", "provenance_ref": "p2"},
        {"sequence": 1, "correction_of": None, "text": "first", "provenance_ref": "p1"},
    ],
    "next_sequence": None,
}


def _context() -> Any:
    return SimpleNamespace(caller=SimpleNamespace(tenant="tenant-a"))


@pytest.mark.spec("ARBORA-OPS-R986")
@pytest.mark.asyncio
async def test_explanation_and_notes_forward_engine_reads_and_refuse_stale_revisions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[tuple[str, dict[str, Any]]] = []
    served: dict[str, Any] = {
        code_explanations.READ_METHOD: EXPLANATION,
        code_explanations.NOTES_METHOD: NOTES,
    }

    async def send(context: Any, method: str, params: dict[str, Any], **_: Any) -> Any:
        sent.append((method, params))
        answer = served[method]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(code_explanations, "engine_send", send)
    context = _context()
    got = (
        await code_explanations.handle_code_explanations_get(
            context,
            {"query_digest": "q1", "repository_revision": "r1"},
            OPS["code.explanations.get"],
        )
    )["value"]
    assert got == EXPLANATION  # a denied step reads denied, unchanged
    # The engine takes the tenant from the verified caller; the body has none.
    assert "tenant" not in sent[0][1]["request"]
    # An answer for another digest or revision is stale, as is an engine refusal.
    with pytest.raises(EngineRefusal) as stale:
        await code_explanations.handle_code_explanations_get(
            context,
            {"query_digest": "q1", "repository_revision": "r2"},
            OPS["code.explanations.get"],
        )
    assert stale.value.code == "STALE_REVISION"
    served[code_explanations.READ_METHOD] = EngineRefusal("STALE_REVISION")
    with pytest.raises(EngineRefusal) as engine_stale:
        await code_explanations.handle_code_explanations_get(
            context,
            {"query_digest": "q1", "repository_revision": "r1"},
            OPS["code.explanations.get"],
        )
    assert engine_stale.value.code == "STALE_REVISION"
    served[code_explanations.READ_METHOD] = {
        k: v for k, v in EXPLANATION.items() if k != "artifact"
    }
    with pytest.raises(OperationRefused) as malformed:
        await code_explanations.handle_code_explanations_get(
            context,
            {"query_digest": "q1", "repository_revision": "r1"},
            OPS["code.explanations.get"],
        )
    assert malformed.value.code == "UNAVAILABLE"

    notes = (
        await code_explanations.handle_code_explanations_notes(
            context,
            {"query_digest": "q1", "after_sequence": 0, "limit": 50},
            OPS["code.explanations.notes"],
        )
    )["value"]
    assert [n["sequence"] for n in notes["notes"]] == [1, 2]  # ascending
    assert notes["next_sequence"] is None
    request = sent[-1][1]["request"]
    assert request["after_sequence"] == 0 and request["limit"] == 50
    for op in OPS.values():
        assert op.scopes == {"kg:read", "source:read"} and op.effect.name == "READ"
