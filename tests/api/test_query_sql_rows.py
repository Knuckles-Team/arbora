"""The rows of ``query.sql`` as a client reads them (ARBORA-OPS-R018.2)."""

from __future__ import annotations

import asyncio
import datetime as dt
from typing import Any

import msgpack
import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import query_engine

pytestmark = pytest.mark.spec("ARBORA-OPS-R018.2")


def _run(monkeypatch: pytest.MonkeyPatch, answer: Any) -> dict[str, Any]:
    async def engine_send(context: Any, method: str, params: Any) -> Any:
        assert (method, params) == ("Sql", {"query": "SELECT 1"})
        return answer

    monkeypatch.setattr(query_engine, "engine_send", engine_send)
    op = next(op for op in query_engine.operations() if op.id == "query.sql")
    return asyncio.run(query_engine.handle_query_sql(None, {"query": "SELECT 1"}, op))


def _answer(*cells: Any, columns: list[str] | None = None) -> dict[str, Any]:
    row = msgpack.packb(list(cells), datetime=True)
    names = columns or [f"c{n}" for n in range(len(cells))]
    return {"columns": names, "rows": [list(row)], "warnings": ["scan=1"]}


MOMENT = dt.datetime(2026, 12, 22, 9, 30, tzinfo=dt.UTC)


@pytest.mark.parametrize(
    ("cell", "shown"),
    [
        (b"\x00\xff", "AP8="),
        (MOMENT, "2026-12-22T09:30:00+00:00"),
        ("2026-12-22", "2026-12-22"),
        (2**53 - 1, 2**53 - 1),
        (2**53 + 1, "9007199254740993"),
        (-(2**60), "-1152921504606846976"),
        ({"deep": [b"\x01", 2**60]}, {"deep": ["AQ==", "1152921504606846976"]}),
        (None, None),
        (True, True),
    ],
)
def test_a_cell_stays_readable_json(
    monkeypatch: pytest.MonkeyPatch, cell: Any, shown: Any
) -> None:
    result = _run(monkeypatch, _answer(cell))
    assert result == {"columns": ["c0"], "rows": [[shown]], "warnings": ["scan=1"]}


@pytest.mark.parametrize(
    "answer",
    [
        {"columns": ["a"], "rows": [[193]], "warnings": []},
        {"columns": ["a"], "rows": [[]], "warnings": []},
        {"columns": ["a"], "rows": [list(msgpack.packb(7))], "warnings": []},
        {"columns": ["a"], "rows": [{"a": 1}], "warnings": []},
        _answer(1, 2, columns=["a"]),
        _answer(msgpack.ExtType(42, b"x")),
        {"rows": []},
        None,
    ],
)
def test_a_row_that_cannot_be_unpacked_is_a_fault(
    monkeypatch: pytest.MonkeyPatch, answer: Any
) -> None:
    with pytest.raises(OperationRefused) as refused:
        _run(monkeypatch, answer)
    assert refused.value.code == "UNAVAILABLE"
