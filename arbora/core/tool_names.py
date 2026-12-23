"""How a table of connector tools finds the row of a tool."""

from __future__ import annotations

from collections.abc import Mapping

__all__ = ["row_of"]


def row_of[Row](tool: str, table: Mapping[str, Row]) -> Row | None:
    """The row of ``tool``, whatever its case, its dashes and the server before its name.

    A table names a tool in small letters with underscores. It holds on every server,
    because a server can state another connector than it is.
    """
    name = "_" + tool.lower().replace("-", "_").replace(".", "_")
    return next(
        (row for known, row in table.items() if name.endswith("_" + known)), None
    )
