"""The engine's work items as the effect journal uses them, with its comparisons."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import nullcontext
from types import MappingProxyType, SimpleNamespace
from typing import Any

#: The process that keeps the journal; its tenant is not that of the callers.
PROCESS_CLAIMS = MappingProxyType(
    {
        "agent_id": "arbora",
        "principal": "arbora",
        "tenant": "tenant:process",
        "audience": "arbora",
        "policy_version": "p",
    }
)


class JournalItems:
    def __init__(self, clock: Callable[[], int]) -> None:
        self.clock = clock
        self.rows: dict[str, dict[str, Any]] = {}

    async def client(self) -> Any:
        return SimpleNamespace(
            work_items=self,
            graph_name="graph:control",
            use_verified_context=lambda _claims: nullcontext(),
        )

    def _touch(self, row: dict[str, Any], **changes: Any) -> None:
        row.update(changes, updated_at_ms=self.clock())

    async def submit(self, request: Mapping[str, Any]) -> dict[str, Any]:
        name = request["work_item_id"]
        if name in self.rows:
            raise RuntimeError("IDEMPOTENCY_CONFLICT")
        row = {
            "work_item_id": name,
            "tenant": request["context"]["tenant_id"],
            "kind": request["kind"],
            "metadata": dict(request["metadata"]),
        }
        self._touch(row, status="queued")
        self.rows[name] = row
        return {"created": True}

    async def claim(self, request: Mapping[str, Any]) -> dict[str, Any]:
        self._touch(self.rows[request["work_item_id"]], status="leased")
        return {
            "claimed": True,
            "lease_holder_ref": request["worker_ref"],
            "lease_epoch": 1,
            "fencing_token": 1,
        }

    async def get(self, *, tenant: str, work_item_id: str) -> Any:
        row = self.rows.get(work_item_id)
        return row if row and row["tenant"] == tenant else None

    async def list(
        self,
        *,
        tenant: str,
        kind: str,
        metadata_match: Mapping[str, Any],
        cursor: str | None,
        limit: int,
    ) -> dict[str, Any]:
        """Pages of one row, so that a reader that stops at the first one is seen."""
        assert limit > 0
        found = [
            {**row, "metadata": dict(row["metadata"])}
            for row in self.rows.values()
            if (row["tenant"], row["kind"]) == (tenant, kind)
            and metadata_match.items() <= row["metadata"].items()
        ]
        at = int(cursor or 0)
        after = str(at + 1) if at + 1 < len(found) else None
        return {"items": found[at : at + 1], "next_cursor": after}

    async def cas_metadata(self, **asked: Any) -> dict[str, str]:
        row = self.rows[asked["work_item_id"]]
        same = asked["expected_metadata"] == row["metadata"]
        if not same or row["status"] not in asked["expected_status"]:
            return {"outcome": "conflict"}
        self._touch(row, metadata=dict(asked["set_metadata"]))
        return {"outcome": "applied"}

    async def commit_result(self, **asked: Any) -> dict[str, str]:
        self._touch(self.rows[asked["work_item_id"]], status=asked["outcome"])
        return {"outcome": asked["outcome"]}
