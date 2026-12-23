"""Operations that wait on an engine scope the pinned catalog lacks (ARBORA-FLEET-R012.2, ARBORA-OPS-R931)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Composite, OpSpec, Verb
from arbora.api.registry.eg_binding import (
    load_catalog,
    load_generated_scopes,
)
from arbora.api.registry.pending_scopes import (
    PendingScopesError,
    apply_pending_scopes,
    load_pending_engine_scopes,
)
from tests.test_served_operation_api import _call, served  # noqa: F401

#: What this release does not offer, because every call would be refused.
WITHDRAWN = (
    "process.plan",
    "process.run",
    "process.approvals.list",
    "process.approval.decide",
    "access.share.grant",
    "access.share.revoke",
    "access.ownership.plan",
    "access.ownership.apply",
    "browser.observe",
    "browser.act",
    "development.run.start",
)


def _fixture_op(op_id: str, *scopes: str) -> OpSpec:
    from arbora.api.ops.knowledge import EngineReply, FlagGetParams

    return OpSpec(
        id=op_id,
        verb=Verb.ASK,
        summary="A curated operation",
        examples=("curated",),
        params=FlagGetParams,
        result=EngineReply,
        binding=Composite(handler="arbora.api.ops.knowledge.handle_flag_get"),
        scopes=frozenset(scopes),
    )


@pytest.mark.spec("ARBORA-FLEET-R012.2")
@pytest.mark.spec("ARBORA-OPS-R931")
def test_an_operation_with_a_listed_scope_is_not_offered(
    served: Any,  # noqa: F811
) -> None:
    pending = frozenset({"future:scope"})
    present = _fixture_op("t.present", "kg:read")
    waiting = _fixture_op("t.waiting", "kg:read", "future:scope")
    ops, errors = apply_pending_scopes([present, waiting], {"kg:read"}, pending)
    assert (ops, errors) == ([present], [])
    # An unlisted missing scope (a misspelling) still stops the build.
    _, errors = apply_pending_scopes(
        [_fixture_op("t.typo", "future:scope", "kg:raed")], {"kg:read"}, pending
    )
    assert errors == ["t.typo: unregistered curated EG scopes: kg:raed"]
    # No door knows it: the call answers like one for a name that never existed.
    app, _client = served
    known = {op.id for op in get_registry()}
    for op_id in (*WITHDRAWN, "process.nothing"):
        assert op_id not in known
        reply = _call(app, op_id, {}, **{"Idempotency-Key": "k1"})
        assert reply.status_code in {404, 405}, (op_id, reply.text)


@pytest.mark.spec("ARBORA-FLEET-R012.2")
def test_every_operation_that_runs_declares_a_right() -> None:
    """Only an operation that refuses, because it waits for the engine, has none."""
    without = [
        op.id
        for op in get_registry()
        if not op.scopes
        and op.binding
        != Composite(handler="arbora.api.ops._pending.refuse_unavailable")
    ]
    assert without == []


@pytest.mark.spec("ARBORA-FLEET-R012.2")
def test_no_listed_scope_is_in_the_pinned_catalog() -> None:
    listed = load_pending_engine_scopes()
    pinned = load_generated_scopes(load_catalog())
    assert listed
    assert not (listed & pinned.keys()), "remove the scope from the pending list"
    registry = get_registry()
    used: set[str] = set()
    for op in registry:
        used |= op.scopes | op.executor_scopes
    assert not (listed & used), "a served operation still holds a pending scope"


@pytest.mark.spec("ARBORA-FLEET-R012.2")
def test_pending_list_must_name_each_scope_once(tmp_path: Any) -> None:
    bad = tmp_path / "pending.yaml"
    bad.write_text("pending_engine_scopes: [a:b, a:b]\n")
    with pytest.raises(PendingScopesError):
        load_pending_engine_scopes.__wrapped__(bad)
