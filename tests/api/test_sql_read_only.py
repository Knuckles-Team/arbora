"""Only a text that certainly reads reaches the engine through ``query.sql``."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import query_engine
from arbora.api.ops.sql_read_only import change_in

pytestmark = pytest.mark.spec("ARBORA-OPS-R018.2")

READS = [
    "SELECT 1",
    "  select id, name from nodes ; ",
    "WITH a AS (SELECT 1 AS n) SELECT n FROM a",
    "VALUES (1), (2)",
    "EXPLAIN SELECT * FROM nodes",
    "-- delete nothing\nSELECT 1 /* drop */;-- done",
    "SELECT 'it''s; DELETE FROM nodes' AS text",
    'SELECT "update", "a""b" FROM nodes',
    r"SELECT id FROM nodes WHERE lower(name) LIKE lower('%50\%_\\%') ESCAPE '\'",
    "SELECT updated_at, created_by FROM nodes\r\nWHERE id = $1",
    "SELECT name FROM nodes WHERE name LIKE'%x%'",
    "SELECT 1e5, 1.5E-3, 2 AS n2 FROM nodes WHERE id=$1",
]
CHANGES = [
    "INSERT INTO nodes (id) VALUES ('x')",
    "UPDATE nodes SET name = 'x'",
    "DELETE FROM nodes",
    "MERGE INTO nodes USING b ON true WHEN MATCHED THEN DELETE",
    "CREATE TABLE t (a INT)",
    "ALTER TABLE t ADD COLUMN b INT",
    "DROP TABLE t",
    "TRUNCATE t",
    "COPY t FROM 'x.csv'",
    "REFRESH MATERIALIZED VIEW v",
    "-- a read\nDELETE FROM nodes",
    "/* a read */ DELETE FROM nodes",
    "WITH a AS (SELECT 1) DELETE FROM nodes",
    "WITH a AS (DELETE FROM nodes RETURNING id) SELECT * FROM a",
    "EXPLAIN ANALYZE DELETE FROM nodes",
    "SELECT 1; DELETE FROM nodes",
    "SELECT 1; SELECT 2",
    "SELECT 1 INTO t",
    "SELECT 1INTO t",
    "SELECT 1e5INTO t",
    "SELECT 1e-3INTO t",
    "SELECT $1INTO t",
    "SELECT .5INTO t",
    "SELECT 1; SELECT 2; UPDATE nodes SET name = 'x'",
    "SELECT 1;\n-- more\nDROP TABLE nodes;",
    "-- a read\n-- SELECT\nUPDATE nodes SET name = 'x'",
    "/* SELECT 1 */ -- and\n INSERT INTO nodes (id) VALUES ('x')",
    "DEL/**/ETE FROM nodes",
    "WITH a AS (INSERT INTO nodes (id) VALUES ('x') RETURNING id) TABLE a",
    "WITH a AS (UPDATE nodes SET name = 'x' RETURNING id), b AS (SELECT 1) SELECT 1",
    "WITH RECURSIVE a AS (SELECT 1) UPDATE nodes SET name = 'x'",
    "WITH a AS (SELECT 1) INSERT INTO nodes (id) SELECT 'x' FROM a",
    "WITH a AS (SELECT 1) /* read */ MERGE INTO nodes USING a ON true",
    "SELECT * FROM (DELETE FROM nodes RETURNING id) AS a",
    "SELECT id FROM nodes FOR UPDATE",
    "DECLARE c CURSOR FOR SELECT id FROM nodes",
    "DECLARE c CURSOR FOR DELETE FROM nodes RETURNING id",
    "FETCH 10 FROM c",
    "SELECT 1; FETCH ALL FROM c",
    "DELETE FROM nodes WHERE CURRENT OF c",
    "CLOSE c",
    "PREPARE p AS DELETE FROM nodes",
    "EXECUTE p",
    "EXPLAIN ANALYZE EXECUTE p",
    "dElEtE FROM nodes",
    "BEGIN",
    "COMMIT",
    "SET role = 'x'",
    "CALL f()",
    "DO $$ BEGIN END $$",
    "SELECT nextval('s')",
    "SELECT \"nextval\" ('s')",
    "SELECT pg_catalog.setval('s', 1)",
    "",
    "/* only a comment */",
]
UNSURE = [
    r"SELECT E'\'; DELETE FROM nodes --'",
    r"SELECT U&'\0027' AS a",
    "SELECT $$x$$",
    "SELECT $a$ ' $a$ ; DELETE FROM nodes",
    "SELECT 'open",
    'SELECT "open',
    "SELECT 1 /* open",
    "SELECT 1 /* a /* b */ DELETE */",
    "SELECT 1 -- a\r; DELETE FROM nodes",
    "SELECT `delete` FROM nodes",
    "SELECT 1\0",
]


def test_no_other_module_names_the_engine_method() -> None:
    """The method can write, so only the handler that checks the text may send it."""
    root = Path(query_engine.__file__).parents[2]
    named = [p.name for p in root.rglob("*.py") if '"Sql"' in p.read_text()]
    assert named == ["query_engine.py"]


@pytest.mark.parametrize("text", READS)
def test_a_read_passes(text: str) -> None:
    assert change_in(text) is None


@pytest.mark.parametrize("text", CHANGES + UNSURE)
def test_anything_else_never_reaches_the_engine(
    monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    async def engine_send(*_: Any) -> Any:
        raise AssertionError("sent to the engine")

    monkeypatch.setattr(query_engine, "engine_send", engine_send)
    op = next(op for op in query_engine.operations() if op.id == "query.sql")
    with pytest.raises(OperationRefused) as refused:
        asyncio.run(query_engine.handle_query_sql(None, {"query": text}, op))
    assert refused.value.code == "INVALID_ARGUMENT"
