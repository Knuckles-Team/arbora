"""Work on one's own tasks needs no right to shared data (ARBORA-OPS-R021.4.5.1.2.1)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.steps import require_scopes
from arbora.api.ops.agents import operations
from arbora.api.policy.eunomia import _base_authorized, op_resource
from arbora.api.registry.registry import authorized
from arbora.core.agent_names import with_own_work
from arbora.security.session import ScopeError
from tests.a2a.test_operation_bridge import session
from tests.api._support import make_verified_caller

pytestmark = pytest.mark.spec("ARBORA-OPS-R021.4.5.1.2.1")

OWN = (
    "agents.run",
    "agents.tasks.message",
    "agents.tasks.continue",
    "agents.tasks.cancel",
)


def _operation(op_id: str) -> Any:
    return next(op for op in operations() if op.id == op_id)


def _admitted(op: Any, *scopes: str) -> bool:
    """The gate's answer; the registry and the policy point must say the same."""
    caller = make_verified_caller("")(effective_scopes=frozenset(scopes))
    passed = require_scopes(op, caller) is None
    assert authorized(op, caller, policy=lambda _op, _caller: True) is passed
    assert _base_authorized(op_resource(op), caller, "invoke") is passed
    return passed


@pytest.mark.parametrize("op_id", OWN)
@pytest.mark.parametrize(
    ("scope", "admitted"),
    [("work:write", True), ("kg:write", True), ("kg:admin", True), ("kg:read", False)],
)
def test_who_may_work_on_their_own_tasks(
    op_id: str, scope: str, admitted: bool
) -> None:
    assert _admitted(_operation(op_id), scope) is admitted


def test_only_two_rights_are_contained_in_the_broader_ones() -> None:
    claims = SimpleNamespace(scopes=frozenset({"work:claim"}))
    assert require_scopes(claims, make_verified_caller("kg:write")()) is not None
    assert with_own_work({"kg:write"}) == {"kg:write", "work:write", "work:submit"}
    assert with_own_work({"kg:read"}) == {"kg:read"}


def test_the_right_to_own_tasks_opens_no_shared_data() -> None:
    assert not _admitted(_operation("rlm.run"), "work:write", "work:submit")
    held = session(frozenset({"work:write"}))
    with pytest.raises(ScopeError):
        held.require_scope("kg:write")


def test_a_session_passes_the_same_check_and_states_nothing_new() -> None:
    held = session(frozenset({"kg:write"}))
    held.require_scope("work:write")
    with pytest.raises(ScopeError):
        held.require_scope("work:claim")
    assert held.scopes == {"kg:write"}
