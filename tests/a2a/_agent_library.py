"""The engine's agent library and components in memory, as the start check reads them.

It follows the engine on what matters here: a head read answers the record or null, a
publish needs the expected revision, an entry's parts must exist at the pinned digest,
and the digest covers the whole draft. The same rules run against the real engine in
``tests/test_agents_start_real_engine.py``.
"""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

from arbora.api.contracts.provisioning import opaque_principal
from arbora.api.domain.agent_host.shipped_library import RUNTIME
from arbora.mcp_server.process_send import require_own

#: The principal under which arbora's process publishes.
PROCESS = "arbora-process"
#: What the engine writes into every published component, whatever the draft says.
STAMPS = {
    "actor_scope": opaque_principal(PROCESS),
    "purpose_id": "agent-component:publish",
    "policy_digest": "sha256:" + "e" * 64,
}
PARTS = ("system_prompt", "model_profile", "tools", "skills", "ontologies")


def _digest(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, default=str)
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def _model(field: str) -> Any:
    """The engine's own draft model, so a draft it would refuse is refused here."""
    from medulla.generated import agent_component, decision

    if field == "entry":
        return decision.AgentLibraryEntryDraft
    return agent_component.AgentComponentDraft


def pins(entry: dict[str, Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for name in PARTS:
        found += entry[name] if isinstance(entry[name], list) else [entry[name]]
    return found


def process() -> str:
    return PROCESS


class Library:
    """``send(method, params, tenant)`` over in-memory heads; ``writes`` counts publishes."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self.bodies: dict[str, bytes] = {}
        self.writes: list[tuple[str, str]] = []
        self.reads = 0
        self.fail_after: int | None = None
        self.broken = False

    def head(self, method: str, name: str) -> dict[str, Any] | None:
        rows = self.rows.get((method, name))
        return rows[-1] if rows else None

    def put(self, method: str, name: str, draft: dict[str, Any]) -> dict[str, Any]:
        rows = self.rows.setdefault((method, name), [])
        row = {
            **draft,
            "definition_digest": _digest(draft),
            "entry_revision": len(rows) + 1,
            "lifecycle": "published",
        }
        rows.append(row)
        return row

    def change(self, method: str, name: str, **fields: Any) -> dict[str, Any]:
        """A later revision with ``fields`` changed, as an administrator writes it."""
        head = dict(self.head(method, name) or {})
        for key in ("definition_digest", "entry_revision", "lifecycle"):
            head.pop(key)
        return self.put(method, name, {**head, **fields})

    def retire(self, method: str, name: str) -> None:
        rows = self.rows[(method, name)]
        rows.append(
            {**rows[-1], "entry_revision": len(rows) + 1, "lifecycle": "retired"}
        )

    async def send(self, method: str, params: dict[str, Any], tenant: str) -> Any:
        """What the check of an agent asks, as arbora's process."""
        require_own(method, params)
        return await self.answer(method, params)

    async def answer(self, method: str, params: dict[str, Any]) -> Any:
        if self.broken:
            raise ConnectionError("the engine is away")
        op = params["op"]
        verb = op.get("op") or op.get("operation")
        if verb == "publish":
            return self._publish(method, op["request"])
        self.reads += 1
        if verb == "content":
            request = op["request"]
            return {"body": list(self.bodies[request["component_id"]])}
        name = str(op.get("component_id") or op.get("agent_id"))
        if verb == "history":
            return list(self.rows.get((method, name), ()))
        assert verb == "current"
        return self.head(method, name)

    async def publisher_send(self, method: str, op: dict[str, Any], key: Any) -> Any:
        return await self.answer(method, {"op": op})

    def _interrupt(self) -> None:
        if self.fail_after is None:
            return
        if self.fail_after == 0:
            raise ConnectionError("interrupted")
        self.fail_after -= 1

    def _require_pinned(self, entry: dict[str, Any]) -> None:
        for pin in pins(entry):
            rows = self.rows.get(("AgentComponent", pin["component_id"]), ())
            assert pin["definition_digest"] in {r["definition_digest"] for r in rows}, (
                pin
            )

    def _publish(self, method: str, request: dict[str, Any]) -> dict[str, Any]:
        self._interrupt()
        field = "entry" if method == "AgentLibrary" else "component"
        draft = request[field]
        name = draft["agent_id" if field == "entry" else "component_id"]
        held = self.head(method, name)
        expected = request["context"]["expected_revision"]
        if expected != (0 if held is None else held["entry_revision"]):
            raise RuntimeError("CONFLICT")
        if field == "entry":
            self._require_pinned(draft)
        _model(field).model_validate(draft)
        if field == "entry" and draft["runtime"] is None:
            # The engine stores the empty contract in full, not the null it was sent.
            draft = {**draft, "runtime": copy.deepcopy(dict(RUNTIME))}
        if field == "component":
            # The engine puts its own facts of the write in place of the ones it was sent.
            draft = {**draft, **STAMPS}
        self.writes.append((method, name))
        return {field: self.put(method, name, draft)}
