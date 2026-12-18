"""The query operations send methods the installed engine client serves."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.ops import query as query_ops
from tests import engine_wire


def _op(op_id: str) -> Any:
    return next(o for o in query_ops.operations() if o.id == op_id)


@pytest.mark.spec("ARBORA-OPS-R995")
@pytest.mark.spec("ARBORA-OPS-R880")
async def test_cross_source_question_is_a_served_method_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from medulla.generated import METHOD_IDS

    assert "CrossSourceQuestion" in METHOD_IDS and "CrossSourceReport" not in METHOD_IDS
    report = {"advisory": "A-1", "reached": ["svc-a"]}
    client = engine_wire.install(
        monkeypatch,
        engine_wire.WireClient({"CrossSourceQuestion": lambda _params: report}),
    )
    result = await query_ops.handle_cross_source_report(
        engine_wire.context(client),
        {"question": "which sources does advisory A-1 reach"},
        _op("query.cross_source_report"),
    )
    assert result["value"] == report
    assert client.calls[0][:2] == (
        "CrossSourceQuestion",
        {"question": "which sources does advisory A-1 reach"},
    )
