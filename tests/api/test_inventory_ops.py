"""The inventory check and transition operations (ARBORA-DEPLOY-R604.4)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import inventory as ops
from arbora.api.registry import Confirm, Effect, Idempotency
from arbora.core.service_endpoints import inventory_digest
from tests.api._inventory_support import write_inventory


class _Context:
    def __init__(self, path: Path | None) -> None:
        self.services: dict[str, Any] = (
            {} if path is None else {"inventory_path": str(path)}
        )


def _check(path: Path | None, **params: Any) -> dict[str, Any]:
    return asyncio.run(ops.handle_endpoint_check(_Context(path), params, None))  # type: ignore[arg-type]


def _apply(path: Path | None, **params: Any) -> dict[str, Any]:
    op = next(o for o in ops.operations() if o.id == "inventory.endpoints.transition")
    return asyncio.run(ops.handle_endpoint_transition(_Context(path), params, op))


def _refusal(path: Path | None, **params: Any) -> OperationRefused:
    with pytest.raises(OperationRefused) as raised:
        _apply(path, **params)
    return raised.value


def _digest(path: Path) -> str:
    return inventory_digest(path.read_bytes())


@pytest.mark.spec("ARBORA-DEPLOY-R604.4")
def test_the_operations_are_declared_with_their_authority() -> None:
    by_id = {o.id: o for o in ops.operations()}
    check = by_id["inventory.endpoints.check"]
    assert check.effect is Effect.READ and check.scopes == frozenset({"ops:read"})
    move = by_id["inventory.endpoints.transition"]
    assert move.confirm is Confirm.PLAN and move.scopes == frozenset({"fleet:control"})
    assert move.idempotency is Idempotency.KEY_REQUIRED


@pytest.mark.spec("ARBORA-DEPLOY-R604.4")
def test_transition_preview_apply_and_each_refusal_writes_nothing(
    tmp_path: Path,
) -> None:
    path = write_inventory(tmp_path)
    before = path.read_bytes()
    shown = _check(path)
    assert [e["service"] for e in shown["entries"]] == ["embed-main", "embed-next"]
    assert shown["entries"][0]["endpoint_set"] is True
    assert "embed-main.invalid" not in str(shown)
    assert shown["violations"] == []

    preview = _check(path, host="host-b", service="embed-next", event="deploy")[
        "preview"
    ]
    assert (
        preview["current_state"] == "planned" and preview["next_state"] == "deploying"
    )
    assert preview["inventory_digest"] == inventory_digest(before)
    drain = _check(path, host="host-a", service="embed-main", event="drain")["preview"]
    assert {v["code"] for v in drain["violations"]} >= {"ROLE_NOT_SERVING"}

    digest = inventory_digest(before)
    cases = [
        (
            _refusal(
                None, host="h", service="s", event="deploy", inventory_digest=digest
            ),
            "INVENTORY_UNCONFIGURED",
        ),
        (
            _refusal(
                path,
                host="host-z",
                service="x",
                event="deploy",
                inventory_digest=digest,
            ),
            "ENDPOINT_NOT_FOUND",
        ),
        (
            _refusal(
                path,
                host="host-b",
                service="embed-next",
                event="drain",
                inventory_digest=digest,
            ),
            "ENDPOINT_TRANSITION_ILLEGAL",
        ),
        (
            _refusal(
                path,
                host="host-a",
                service="embed-main",
                event="drain",
                inventory_digest=digest,
            ),
            "ROUTING_RULE_BROKEN",
        ),
        (
            _refusal(
                path,
                host="host-b",
                service="embed-next",
                event="deploy",
                inventory_digest="sha256:" + "0" * 64,
            ),
            "INVENTORY_STALE",
        ),
    ]
    for refused, code in cases:
        assert refused.code == code
    assert cases[2][0].details["allowed"] == ["abandon", "deploy"]
    assert {v["code"] for v in cases[3][0].details["violations"]} == {
        "ROLE_NOT_SERVING"
    }
    assert path.read_bytes() == before


@pytest.mark.spec("ARBORA-DEPLOY-R604.4")
def test_apply_changes_only_the_two_state_lines(tmp_path: Path) -> None:
    real = write_inventory(tmp_path)
    link = tmp_path / "link.yml"
    link.symlink_to(real)
    before = real.read_text().split("\n")
    done = _apply(
        link,
        host="host-b",
        service="embed-next",
        event="deploy",
        inventory_digest=_digest(real),
    )
    assert done["state"] == "deploying" and done["previous_state"] == "planned"
    assert link.is_symlink() and real.exists()
    after = real.read_text().split("\n")
    assert len(after) == len(before)
    changed = [i for i, (a, b) in enumerate(zip(before, after, strict=True)) if a != b]
    assert len(changed) == 2
    assert after[changed[0]].strip().startswith("state: deploying")
    assert after[changed[1]].strip().startswith("state_since: ")
    assert "# the live embedder" in real.read_text()
    assert 'state_since: "2026-01-01"' in real.read_text()

    # A field the entry lacks is inserted after its last key, at its indent.
    bare = tmp_path / "bare.yml"
    bare.write_text(
        "g:\n  hosts:\n    h:\n      services:\n        - name: s\n          kind: k\n"
        "          state: planned\n        - name: t\n          kind: k\n"
    )
    _apply(
        bare,
        host="h",
        service="s",
        event="deploy",
        inventory_digest=_digest(bare),
    )
    lines = bare.read_text().split("\n")
    assert lines[6] == "          state: deploying"
    assert lines[7].startswith("          state_since: 20")
    assert lines[8] == "        - name: t"
