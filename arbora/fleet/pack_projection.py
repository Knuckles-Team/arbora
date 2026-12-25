"""How the engine projected the pack of one connector (ARBORA-FLEET-R041.19)."""

from __future__ import annotations

from typing import Any, NamedTuple


class Projection(NamedTuple):
    """What the engine says about the projection of one pack."""

    state: str = "none"
    code: str = ""
    detail: str = ""


#: The schema of the pack is too large to compose, and nothing else is wrong: the pack
#: works without mappings and typed queries (ARBORA-FLEET-R041.19).
SCHEMA_TOO_LARGE = frozenset(
    {
        "ATTACH_PACK_SCHEMA_TOO_LARGE",
        "SCHEMA_SOURCES_TOO_LARGE",
        "VALIDATION_BUDGET_EXCEEDED",
    }
)


#: The pack is imported, and the engine's catalog did not hold it when the wait ended.
NOT_SHOWN_IN_TIME = "PACK_NOT_SHOWN_IN_TIME"

#: The code of a failed projection to which the engine gives none.
UNNAMED_FAILURE = "PROJECTION_FAILED"


def failed_projection(connector: str, found: Projection, graph: str) -> dict[str, Any]:
    """What the report of a connector says about a projection that failed."""
    note: dict[str, Any] = {
        "connector": connector,
        "code": found.code or UNNAMED_FAILURE,
        "graph_name": graph,
    }
    if found.code not in SCHEMA_TOO_LARGE:
        return {"onboarding_state": "imported_projection_failed", "projection": note}
    note |= {
        "detail": found.detail,
        "missing": ["source mappings", "typed queries"],
    }
    return {"onboarding_state": "imported_without_schema", "projection": note}


def late_projection(connector: str, graph: str) -> dict[str, Any]:
    """What the report of a connector says when the engine did not show it in time."""
    note = {"connector": connector, "code": NOT_SHOWN_IN_TIME, "graph_name": graph}
    return {"onboarding_state": "imported_not_shown", "projection": note}


def projection_of(status: Any) -> Projection:
    found = status.projection
    return Projection(
        str(getattr(found, "projection", "none")),
        str(getattr(found, "code", "") or ""),
        str(getattr(found, "detail", "") or ""),
    )
