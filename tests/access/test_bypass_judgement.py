"""One table says what the bypass covers, and every door asks it."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.access.bypass_approvals import BypassApprovals
from arbora.access.bypass_judgement import Act, bypass_covers
from arbora.api.invoke.plan import _only_a_person
from arbora.core.rights_words import is_rights_operation, names_rights

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.29.3")


@pytest.mark.parametrize(
    ("act", "covered"),
    [
        (Act(), True),
        (Act(leaves=True), True),
        (Act(after_secrets=True), True),
        (Act(pays=True), False),
        (Act(two_people=True), False),
        (Act(persons_own=True), False),
        (Act(leaves=True, after_secrets=True), False),
    ],
)
def test_every_door_and_every_exception(act: Act, covered: bool) -> None:
    assert bypass_covers(act) is covered


@pytest.mark.parametrize("fact", ["pays", "two_people", "persons_own"])
def test_an_exception_is_never_even_looked_up(fact: str) -> None:
    """Nothing about the switch is read, so no state of it can let such an act through."""
    check = BypassApprovals(None, None)  # type: ignore[arg-type]
    session: Any = SimpleNamespace(tenant="tenant:one")
    assert asyncio.run(check.lets(session, Act(**{fact: True}), "s1")) is None


@pytest.mark.parametrize(
    ("tool", "arguments", "rights"),
    [
        ("create_user", {}, True),
        ("setRolePermissions", {}, True),
        ("gitlab-api-key-rotate", {}, True),
        ("manage", {"action": "reset_password"}, True),
        ("repo_add_collaborator", {}, True),
        ("create_page", {"title": "The users of our product"}, False),
        ("delete_volume", {"name": "data"}, False),
    ],
)
def test_a_tool_about_rights_stays_with_the_person(
    tool: str, arguments: dict[str, Any], rights: bool
) -> None:
    assert names_rights(tool, arguments) is rights


@pytest.mark.parametrize(
    "op_id",
    [
        "fleet.server.approve_endpoint",
        "fleet.server.release_hold",
        "fleet.server.admit",
        "skills.tier.promote",
        "entity.approve_link",
        "agents.autonomy.lift",
        "catalog.trust_flag.set",
    ],
)
@pytest.mark.parametrize("asked_by_run", ["", "run-1"])
def test_what_arbora_trusts_stays_with_the_person(
    op_id: str, asked_by_run: str
) -> None:
    grant = {
        "op_id": op_id,
        "asked_by_run": asked_by_run,
        "pays": "",
        "only_a_person": "",
        "gate_by_operator": False,
    }
    assert _only_a_person(grant)
    assert not _only_a_person({**grant, "op_id": "workflows.create"})


def test_every_operation_about_people_and_rights_is_known() -> None:
    from arbora.api.ops.registry_factory import get_registry

    def about_rights(scopes: frozenset[str]) -> bool:
        beginnings = ("identity:admin", "rbac:", "approvals:decide")
        return any(scope.startswith(beginnings) for scope in scopes)

    found = [
        op.id
        for op in get_registry()
        if op.effect.value != "read" and about_rights(op.scopes)
    ]
    assert found and all(map(is_rights_operation, found)), found
    assert is_rights_operation("ops.config.set")
    assert is_rights_operation("skills.tier.promote")
    assert not is_rights_operation("workflows.create")
