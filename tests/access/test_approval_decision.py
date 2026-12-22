"""Whether an approval counts (ARBORA-OPS-R918.15): one function, refusing by default."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest

from arbora.access.approval_decision import (
    ApprovalAuthority,
    ApprovalRefusal,
    Gate,
    length_delimited_digest,
    principal_fingerprint,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.spec("ARBORA-OPS-R918.15")]

NOW = 1_000_000
T = "t1"
GATE = Gate(frozenset({"operator"}))
GRANT = {"op_id": "host.remove", "request_digest": "d", "proposer": "agent:a"}


class Coded(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Directory:
    """The engine's answers for one tenant; a test changes the fields."""

    def __init__(self) -> None:
        self.links = {("idp", "sub-ann"): "usr:ann", ("idp", "sub-bob"): "usr:bob"}
        self.providers = ["idp"]
        self.users = [
            {"principal_id": f"usr:{n}", "username": n, "kind": "human"}
            | {"status": "active", "roles": ["user"]}
            for n in ("ann", "bob")
        ]
        self.members = {"usr:ann": "local"}
        self.error: Exception | None = None

    async def read(self, _tenant, _family, op, request, *, expect) -> Any:
        if self.error is not None:
            raise self.error
        if expect == "idps":
            return [{"idp_id": name} for name in self.providers]
        if expect == "linked_principal":
            key = (request["idp_id"], request["subject"])
            return {"principal_id": self.links.get(key)}
        if expect == "groups":
            return [
                {
                    "group_id": "action-approvers",
                    "roles": ["action-approvers", "operator"],
                    "members": self.members,
                }
            ]
        assert (op, expect) == ("list", "users")
        after = request["after"] or ""
        rows = sorted(self.users, key=lambda u: u["principal_id"])
        return [u for u in rows if u["principal_id"] > after][: request["limit"]]


class Records:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.guard: bool | Exception = True

    async def guarded(self, _tenant) -> bool:
        if isinstance(self.guard, Exception):
            raise self.guard
        return self.guard

    async def create(self, _tenant, node_id, properties) -> None:
        self.rows.setdefault(node_id, dict(properties))

    async def read(self, _tenant, node_id) -> Mapping[str, Any] | None:
        return self.rows.get(node_id)


class Case:
    """One item, its directory and its records; ``approve`` acts as the engine would."""

    def __init__(self, *, provider: str = "idp") -> None:
        self.directory, self.records = Directory(), Records()
        self.authority = ApprovalAuthority(
            self.directory, self.records, provider=provider
        )
        self.gate = GATE
        self.proposer = "agent:a"
        self.expected: dict[str, Any] | None = dict(GRANT)
        self.lease: dict[str, Any] = {
            "lease_id": "action_approval:1",
            "kind": "action.approval",
            "status": "active",
            "revision": 1,
            "grant": dict(GRANT),
            "expires_at_ms": NOW + 600_000,
            "hard_expires_at_ms": NOW + 600_000,
        }

    async def record(self, subject: str, *, mfa: int | None = NOW) -> Any:
        return await self.authority.record(
            self.lease,
            tenant=T,
            subject=subject,
            proposer=self.proposer,
            gate=self.gate,
            expected=self.expected,
            mfa_at_ms=mfa,
            now_ms=NOW,
        )

    def close(self, subject: str, status: str = "consumed", at: int = NOW + 5) -> None:
        self.lease |= {
            "status": status,
            "revision": self.lease["revision"] + 1,
            "decided_by": principal_fingerprint(subject),
            "updated_at_ms": at,
        }

    async def approve(self, subject: str = "sub-ann", **options: Any) -> None:
        await self.record(subject, **options)
        self.close(subject)

    async def verify(self, now_ms: int = NOW + 10) -> Any:
        return await self.authority.verify(
            self.lease,
            tenant=T,
            proposer=self.proposer,
            gate=self.gate,
            expected=self.expected,
            now_ms=now_ms,
        )

    async def reason(self, now_ms: int = NOW + 10) -> str:
        with pytest.raises(ApprovalRefusal) as refused:
            await self.verify(now_ms)
        assert refused.value.next_step
        return refused.value.reason


async def test_a_person_of_the_group_approves_and_is_named() -> None:
    case = Case()
    await case.approve()
    done = await case.verify()
    assert (done.person, done.name, done.subject) == ("usr:ann", "ann", "sub-ann")
    assert done.sole_approver is False and done.decided_at_ms == NOW + 5


async def test_a_closed_lease_without_a_recorded_decision_does_not_count() -> None:
    case = Case()
    case.close("sub-ann")
    assert await case.reason() == "decider_unknown"
    del case.lease["decided_by"]
    assert await case.reason() == "decider_unknown"


async def test_a_decider_named_inside_the_grant_is_never_read() -> None:
    case = Case()
    await case.approve()
    case.lease["decided_by"] = principal_fingerprint("agent:a")
    case.lease["grant"]["decided_by"] = principal_fingerprint("sub-ann")
    case.expected = dict(case.lease["grant"])
    assert await case.reason() == "approval_content_invalid"


@pytest.mark.parametrize(
    "change", [{"note": "harmless"}, {"op_id": "other"}, {"gate_class": "x"}]
)
async def test_the_whole_grant_is_compared(change: dict[str, str]) -> None:
    case = Case()
    await case.approve()
    case.lease["grant"] |= change
    assert await case.reason() == "approval_content_changed"


async def test_a_request_nobody_can_compute_again_is_refused_and_says_how_to_go_on() -> (
    None
):
    case = Case()
    case.expected = None
    with pytest.raises(ApprovalRefusal) as refused:
        await case.record("sub-ann")
    assert refused.value.reason == "approval_not_verifiable"
    assert "ask again" in refused.value.next_step


@pytest.mark.parametrize("subject", ["sub-bob", "agent:a", "arbora"])
async def test_nobody_outside_the_group_decides(subject: str) -> None:
    case = Case()
    with pytest.raises(ApprovalRefusal) as refused:
        await case.record(subject)
    assert refused.value.reason in {"decider_not_approver", "decider_not_linked"}
    case.close(subject)
    assert await case.reason() == "decider_unknown"


async def test_a_person_removed_before_the_use_no_longer_counts() -> None:
    case = Case()
    await case.approve()
    case.directory.members = {"usr:bob": "local"}
    assert await case.reason() == "decider_not_approver"


@pytest.mark.parametrize(
    "change", [{"status": "disabled"}, {"kind": "service"}, {"kind": None}]
)
async def test_only_an_active_person_counts(change: dict[str, Any]) -> None:
    case = Case()
    await case.approve()
    case.directory.users[0] |= change
    assert await case.reason() == "decider_not_linked"


async def test_a_link_moved_after_the_decision_refuses() -> None:
    case = Case()
    case.directory.members["usr:bob"] = "local"
    await case.approve()
    case.directory.links["idp", "sub-ann"] = "usr:bob"
    assert await case.reason() == "decider_changed"


async def test_the_same_subject_at_two_providers_is_nobody() -> None:
    case = Case()
    await case.approve()
    case.directory.providers.append("other")
    case.directory.links["other", "sub-ann"] = "usr:bob"
    assert await case.reason() == "decider_not_linked"


async def test_a_record_of_a_failed_attempt_supports_no_later_step() -> None:
    case = Case()
    await case.record("sub-ann")
    case.lease["revision"] += 1  # another writer moved the lease in between
    case.close("sub-ann")
    assert await case.reason() == "decider_unknown"


async def test_an_occupied_record_id_is_accepted_only_with_equal_content() -> None:
    case = Case()
    await case.record("sub-ann")
    await case.record("sub-ann")  # the same decision again
    (row,) = case.records.rows.values()
    row["approver"] = "usr:bob"
    with pytest.raises(ApprovalRefusal) as refused:
        await case.record("sub-ann")
    assert refused.value.reason == "decision_record_differs"


async def test_the_sole_approver_approves_an_own_request_in_person() -> None:
    case = Case()
    case.proposer = "sub-ann"
    await case.approve(mfa=NOW - 300_000 + 5)
    done = await case.verify()
    assert done.sole_approver is True


async def test_an_own_request_needs_a_fresh_second_factor_until_the_decision() -> None:
    case = Case()
    case.proposer = "sub-ann"
    for mfa in (None, NOW - 300_001, NOW + 1):
        with pytest.raises(ApprovalRefusal) as refused:
            await case.record("sub-ann", mfa=mfa)
        assert refused.value.reason == "second_factor_too_old"
    await case.record("sub-ann", mfa=NOW - 299_999)
    case.close("sub-ann", at=NOW + 100)
    assert await case.reason(NOW + 200) == "second_factor_too_old"


async def test_with_a_second_approver_nobody_approves_an_own_request() -> None:
    case = Case()
    case.proposer = "sub-ann"
    await case.approve()
    case.directory.members["usr:bob"] = "local"
    assert await case.reason() == "another_approver_exists"


async def test_a_second_identity_of_the_same_person_is_the_same_person() -> None:
    case = Case()
    case.directory.links["idp", "sub-ann-2"] = "usr:ann"
    case.directory.members["usr:bob"] = "local"
    case.proposer = "sub-ann-2"
    with pytest.raises(ApprovalRefusal) as refused:
        await case.record("sub-ann")
    assert refused.value.reason == "another_approver_exists"


async def test_a_proposer_linked_twice_is_still_the_same_person() -> None:
    case = Case()
    case.directory.members["usr:bob"] = "local"
    case.directory.providers.append("other")
    case.directory.links["idp", "sub-p"] = "usr:bob"
    case.directory.links["other", "sub-p"] = "usr:ann"
    case.proposer = "sub-p"
    with pytest.raises(ApprovalRefusal, match="another_approver_exists"):
        await case.record("sub-ann")


@pytest.mark.parametrize(
    ("guard", "reason"),
    [(False, "record_guard_absent"), (OSError("gone"), "record_guard_unreadable")],
)
async def test_an_engine_that_does_not_reserve_the_records_supports_no_approval(
    guard: bool | Exception, reason: str
) -> None:
    case = Case()
    await case.approve()
    case.records.guard = guard
    assert await case.reason() == reason
    with pytest.raises(ApprovalRefusal, match="already_decided"):
        await case.record("sub-ann")


async def test_an_own_money_request_needs_a_tenant_of_one_person() -> None:
    case = Case()
    case.proposer = "sub-ann"
    case.gate = Gate(GATE.approver_roles, money=True)
    with pytest.raises(ApprovalRefusal) as refused:
        await case.record("sub-ann")
    assert refused.value.reason == "another_approver_exists"
    del case.directory.users[1]
    await case.approve()
    assert (await case.verify()).sole_approver is True


async def test_the_gate_of_now_names_the_approvers() -> None:
    case = Case()
    await case.approve()
    case.gate = Gate(frozenset({"legal"}))
    assert await case.reason() == "decider_not_approver"
    case.gate = Gate(GATE.approver_roles, two_person=True)
    assert await case.reason() == "two_people_not_recordable"


@pytest.mark.parametrize(
    ("error", "reason", "step"),
    [
        (Coded("IDENTITY_NOT_INITIALIZED"), "directory_not_claimed", "claim"),
        (Coded("IDENTITY_NOT_AUTHORIZED"), "directory_unreadable", "identity:read"),
        (OSError("gone"), "directory_unreadable", "identity:read"),
    ],
)
async def test_an_unreadable_directory_names_the_missing_step(
    error: Exception, reason: str, step: str
) -> None:
    case = Case()
    await case.approve()
    case.directory.error = error
    with pytest.raises(ApprovalRefusal) as refused:
        await case.verify()
    assert refused.value.reason == reason and step in refused.value.next_step


async def test_every_page_of_the_directory_is_read() -> None:
    case = Case()
    case.directory.users += [
        {"principal_id": f"usr:a{i:04}", "username": f"a{i}", "kind": "human"}
        | {"status": "active", "roles": ["operator"] if i == 250 else []}
        for i in range(300)
    ]
    case.proposer = "sub-ann"
    with pytest.raises(ApprovalRefusal) as refused:
        await case.record("sub-ann")
    assert refused.value.reason == "another_approver_exists"


async def test_the_lease_itself_must_be_closed_in_time() -> None:
    case = Case()
    assert await case.reason() == "approval_pending"
    await case.approve()
    assert await case.reason(NOW + 600_000) == "approval_expired"
    case.lease["status"] = "revoked"
    assert await case.reason() == "approval_denied"
    case.lease["kind"] = "arbora.plan"
    assert await case.reason() == "approval_absent"


async def test_a_running_call_is_judged_by_the_time_its_plan_was_consumed() -> None:
    case = Case()
    await case.approve()

    async def verify(consumed_at_ms: int) -> Any:
        return await case.authority.verify(
            case.lease,
            tenant=T,
            proposer=case.proposer,
            gate=case.gate,
            expected=case.expected,
            now_ms=NOW + 700_000,
            consumed_at_ms=consumed_at_ms,
        )

    assert (await verify(NOW + 599_999)).person == "usr:ann"
    with pytest.raises(ApprovalRefusal, match="approval_expired"):
        await verify(NOW + 600_000)
    case.directory.members = {}
    with pytest.raises(ApprovalRefusal, match="decider_not_approver"):
        await verify(NOW + 599_999)


async def test_without_a_provider_the_directory_id_signs_in_itself() -> None:
    case = Case(provider="")
    await case.approve("usr:ann")
    assert (await case.verify()).person == "usr:ann"


async def test_a_digest_over_parts_has_no_ambiguous_border() -> None:
    assert length_delimited_digest("a", "bc") != length_delimited_digest("ab", "c")
