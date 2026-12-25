"""Two attached databases that the engine reads in place (ARBORA-ACCEPTANCE-R007).

One system knows the services, the other one their owners. Nothing copies a row: each is a
SQLite file that the engine reads when somebody asks.
"""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from typing import Any

from tests.scenarios._use_case_systems import Systems

__all__ = [
    "CASE",
    "ENGINE_ROOTS",
    "QUERIES",
    "STEPS",
    "attach",
    "fill",
    "held",
    "with_steps",
]

CASE = "virtual-graph-across-systems"
#: The setting of the engine that names the folders of such files.
ENGINE_ROOTS = "MEDULLA_FOREIGN_SQLITE_ALLOWED_ROOTS"
_COLUMNS = {
    "service-map": ("services", ("id", "service", "uses")),
    "owner-register": ("owners", ("id", "owner")),
}
#: What a person asks each database for: only the columns that the question needs.
QUERIES: tuple[Mapping[str, Any], ...] = (
    {
        "name": "service-map",
        "columns": ["id", "service"],
        "predicates": [{"column": "uses", "comparison": "Eq", "value": "orders"}],
    },
    {"name": "owner-register", "columns": ["id", "owner"], "predicates": []},
)
#: The operations of arbora that do the steps of the case.
STEPS: Mapping[str, str] = {
    "choose": "federation.sources.list",
    "ask": "federation.sources.columns",
}


def with_steps(case: dict[str, Any]) -> dict[str, Any]:
    """The case of the catalogue with the operations that a person uses for its steps.

    The page names methods of the engine there.
    """
    if case["id"] != CASE:
        return case
    steps = [{**step, "tool": STEPS.get(step["id"], "")} for step in case["steps"]]
    return {**case, "steps": steps}


def _path(folder: Path, name: str) -> Path:
    return folder / f"{name}.sqlite"


def fill(folder: Path, systems: Systems) -> None:
    """Give both databases the values of this run."""
    services = [
        *((number, name, "orders") for number, name in enumerate(systems.services, 1)),
        (90, "newsletter", "mailing"),
    ]
    owners = [*enumerate(systems.owners, 1), (90, "Mara Lind")]
    for name, rows in (("service-map", services), ("owner-register", owners)):
        table, columns = _COLUMNS[name]
        with closing(sqlite3.connect(_path(folder, name))) as held, held:
            held.execute(f"DROP TABLE IF EXISTS {table}")
            fields = ", ".join(f"{column} TEXT" for column in columns[1:])
            held.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, {fields})")
            marks = ", ".join("?" * len(columns))
            held.executemany(f"INSERT INTO {table} VALUES ({marks})", rows)  # noqa: S608


async def attach(client: Any, graph: str, folder: Path) -> None:
    """Register both databases as sources of the caller of ``client``."""
    from medulla.generated import send_by_id

    for name, (table, columns) in _COLUMNS.items():
        file = {"path": str(_path(folder, name)), "table": table}
        source = {"SqliteFile": {**file, "columns": list(columns)}}
        await send_by_id(
            client,
            "RegisterForeignSource",
            {"name": name, "source": source},
            graph,
            idempotency_key=uuid.uuid4().hex,
        )


def held(systems: Systems) -> str:
    """What the databases say, for the figures of an answer."""
    return " ".join([*systems.services, *systems.owners])
