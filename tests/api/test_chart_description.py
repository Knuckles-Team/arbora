"""What a rendered chart reports, in words (ARBORA-OPS-R933)."""

from __future__ import annotations

import re
from typing import Any

import pytest
from pydantic import ValidationError

from arbora.api.ops import charts

pytestmark = pytest.mark.spec("ARBORA-OPS-R933")


async def _described(view: dict[str, Any], spec: dict[str, Any] | None = None) -> Any:
    params = charts.ChartDescribeParams(view_result=view, spec=spec or {})
    return await charts.handle_chart_describe(None, params.model_dump(), None)  # type: ignore[arg-type]


async def test_each_statement_follows_from_the_result() -> None:
    view = {"row_count": 1234, "lod_tier": "binned", "exact": False, "reduction": "m4"}
    answer = await _described(view, {"marks": [{"kind": "line"}]})
    assert {name: answer[name] for name in view} == view
    assert answer["mark"] == "line"
    assert "1234" in answer["summary"].replace(",", "")
    assert "Approximated" in answer["summary"]
    assert "m4" in answer["summary"]


async def test_an_absent_fact_is_not_stated() -> None:
    answer = await _described({"exact": True})
    assert answer["row_count"] is None
    assert "Approximated" not in answer["summary"]
    assert not re.search(r"\d", answer["summary"])


def test_an_empty_result_is_refused() -> None:
    with pytest.raises(ValidationError):
        charts.ChartDescribeParams(view_result={})
