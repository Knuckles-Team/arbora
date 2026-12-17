"""The published task-plan feature-schema pins every served harness binds (ARBORA-OPS-R867)."""

from __future__ import annotations

from typing import Any


class SchemaPins:
    """The published task-plan feature-schema pin of every tenant."""

    def pin_for(self, tenant: str) -> dict[str, Any]:
        return {"component": "feature-schema", "tenant": tenant}
