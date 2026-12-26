"""Whether an approval counts (ARBORA-OPS-R918.15): one function, refusing by default."""

from __future__ import annotations

from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.access.approval_decision import (
    ApprovalAuthority,
    ApprovalRefusal,
    Gate,
    Way,
    is_directory_id,
    length_delimited_digest,
    principal_fingerprint,
)
from arbora.api.ops.approval_ports import ExpectedGrants
from arbora.security.actor_context import ActorContext, SessionUse

pytestmark = [pytest.mark.asyncio, pytest.mark.spec("ARBORA-OPS-R918.15")]

NOW = 1_000_000
T = "t1"
GATE = Gate(frozenset({"operator"}))
GRANT = {"op_id": "host.remove", "request_digest": "d", "proposer": "agent:a"} | {
    "proposer_kind": "service",
    "arguments": "{}",
}


class Coded(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Directory:
    """The engine's answers for one tenant; a test changes the fields."""

    def __init__(self) -> None:
        self.links = {("idp", "sub-ann"): "usr:ann", ("idp", "sub-bob"): "usr:bob"}
        self.providers = ["idp"]
        self.users: list[dict[str, Any]] = [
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

    async def newest_auto(self, _tenant, person, since_ms, limit) -> list[Any]:
        rows = [
            row
            for row in self.rows.values()
            if (row.get("decision"), row.get("approver")) == ("auto_approved", person)
            and row["at_ms"] >= since_ms
        ]
        return sorted(rows, key=lambda row: -row["at_ms"])[:limit]


class Case:
    """One item, its directory and its records; ``approve`` acts as the engine would."""

    def __init__(self, *, provider: str = "idp", clients: Any = ()) -> None:
        self.directory, self.records = Directory(), Records()
        self.authority = ApprovalAuthority(
            self.directory,
            self.records,
            provider=provider,
            clients=frozenset(clients),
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

    def propose_as(self, proposer: str, over: str = "") -> None:
        self.proposer = proposer
        self.expected = {**GRANT, "proposer": proposer, "proposer_kind": "human"}
        self.expected["asked_over"] = over
        self.lease["grant"] = dict(self.expected)

    async def record(
        self,
        subject: str,
        *,
        mfa: int | None = NOW,
        client: str = "",
        here: bool = False,
    ) -> Any:
        return await self.authority.record(
            self.lease,
            tenant=T,
            subject=subject,
            proposer=self.proposer,
            gate=self.gate,
            expected=self.expected,
            way=Way(client=client, here=here, mfa_at_ms=mfa),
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


@pytest.mark.spec("ARBORA-IDENTITY-R009.3")
async def test_a_person_whom_the_door_looked_up_approves_by_their_id() -> None:
    case = Case(clients={"page"})
    await case.approve("usr:ann", client="page", mfa=None, here=True)
    assert (await case.verify()).person == "usr:ann"


@pytest.mark.spec("ARBORA-IDENTITY-R009.3")
@pytest.mark.parametrize(
    ("name", "reason"),
    [("usr:nobody", "decider_not_linked"), ("usr:bob", "decider_not_approver")],
)
async def test_an_id_alone_makes_nobody_an_approver(name: str, reason: str) -> None:
    case = Case(clients={"page"})
    with pytest.raises(ApprovalRefusal) as refused:
        await case.record(name, client="page", here=True)
    assert refused.value.reason == reason


@pytest.mark.spec("ARBORA-IDENTITY-R009.3")
async def test_only_the_lookup_at_the_door_makes_a_name_a_directory_id() -> None:
    def session(**facts: Any) -> Any:
        return SimpleNamespace(
            actor=ActorContext(actor_id="usr:ann", **facts, used_by=SessionUse.REQUEST)
        )

    assert is_directory_id(session(person_id="usr:ann"), "usr:ann")
    assert not is_directory_id(session(), "usr:ann")
    assert not is_directory_id(session(person_id="usr:ann"), "usr:bob")
    assert not is_directory_id(None, "")
    authority = Case().authority
    assert await authority.person_of(T, "usr:ann", here=True) == "usr:ann"
    assert await authority.person_of(T, "usr:ann", here=False) is None
    assert await authority.person_of(T, "usr:nobody", here=True) is None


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
    case.propose_as("sub-ann")
    await case.approve(mfa=NOW - 300_000 + 5)
    done = await case.verify()
    assert done.sole_approver is True


async def test_an_own_request_needs_a_fresh_second_factor_until_the_decision() -> None:
    case = Case()
    case.propose_as("sub-ann")
    for mfa in (None, NOW - 300_001, NOW + 1):
        with pytest.raises(ApprovalRefusal) as refused:
            await case.record("sub-ann", mfa=mfa)
        assert refused.value.reason == "second_factor_too_old"
    await case.record("sub-ann", mfa=NOW - 299_999)
    case.close("sub-ann", at=NOW + 100)
    assert await case.reason(NOW + 200) == "second_factor_too_old"


async def test_with_a_second_approver_nobody_approves_an_own_request() -> None:
    case = Case()
    case.propose_as("sub-ann")
    await case.approve()
    case.directory.members["usr:bob"] = "local"
    assert await case.reason() == "another_approver_exists"


async def test_a_second_identity_of_the_same_person_is_the_same_person() -> None:
    case = Case()
    case.directory.links["idp", "sub-ann-2"] = "usr:ann"
    case.directory.members["usr:bob"] = "local"
    case.propose_as("sub-ann-2")
    with pytest.raises(ApprovalRefusal) as refused:
        await case.record("sub-ann")
    assert refused.value.reason == "another_approver_exists"


async def test_a_proposer_linked_twice_is_still_the_same_person() -> None:
    case = Case()
    case.directory.members["usr:bob"] = "local"
    case.directory.providers.append("other")
    case.directory.links["idp", "sub-p"] = "usr:bob"
    case.directory.links["other", "sub-p"] = "usr:ann"
    case.propose_as("sub-p")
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


async def test_a_proposer_named_by_the_directory_is_the_same_person() -> None:
    case = Case()
    case.directory.members["usr:bob"] = "local"
    case.propose_as("usr:ann")
    with pytest.raises(ApprovalRefusal, match="another_approver_exists"):
        await case.record("sub-ann")


@pytest.mark.parametrize("proposer", ["", principal_fingerprint("agent:a"), "agent:b"])
async def test_a_check_that_does_not_name_the_proposer_refuses(proposer: str) -> None:
    case = Case()
    await case.approve()
    case.proposer = proposer
    assert await case.reason() == "proposer_unknown"
    with pytest.raises(ApprovalRefusal, match="proposer_unknown"):
        await case.record("sub-ann")


async def test_a_person_without_an_entry_cannot_be_compared() -> None:
    case = Case()
    case.propose_as("sub-unknown")
    with pytest.raises(ApprovalRefusal, match="proposer_not_linked"):
        await case.record("sub-ann")
    # A verified service has no entry and is still not the person.
    case.expected = {**case.lease["grant"], "proposer_kind": "service"}
    case.lease["grant"] = dict(case.expected)
    await case.approve()
    assert (await case.verify()).sole_approver is False


async def test_an_item_of_another_tenant_is_absent() -> None:
    case = Case()
    await case.approve()
    case.lease["tenant"] = "t2"
    assert await case.reason() == "approval_absent"


async def test_an_own_money_request_needs_a_tenant_of_one_person() -> None:
    case = Case()
    case.propose_as("sub-ann")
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
        (Coded("IDENTITY_NOT_INITIALIZED"), "directory_not_claimed", "setup"),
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
    case.propose_as("sub-ann")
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


async def test_an_item_nobody_decided_expires() -> None:
    case = Case()
    with pytest.raises(ApprovalRefusal, match="approval_pending"):
        await _verify_consumed(case, NOW + 1, NOW + 2)
    with pytest.raises(ApprovalRefusal, match="approval_expired"):
        await _verify_consumed(case, NOW + 1, NOW + 700_000)


async def _verify_consumed(case: Case, consumed_at_ms: int, now_ms: int) -> Any:
    return await case.authority.verify(
        case.lease,
        tenant=T,
        proposer=case.proposer,
        gate=case.gate,
        expected=case.expected,
        now_ms=now_ms,
        consumed_at_ms=consumed_at_ms,
    )


async def test_a_running_call_is_judged_by_the_time_its_plan_was_consumed() -> None:
    case, later = Case(), NOW + 700_000
    await case.approve()
    in_time = NOW + 599_999
    assert (await _verify_consumed(case, in_time, later)).person == "usr:ann"
    with pytest.raises(ApprovalRefusal, match="approval_expired"):
        await _verify_consumed(case, NOW + 600_000, later)
    case.directory.members = {}
    with pytest.raises(ApprovalRefusal, match="decider_not_approver"):
        await _verify_consumed(case, in_time, later)


@pytest.mark.parametrize("consumed_at_ms", [0, -1, NOW + 4, NOW + 11])
async def test_a_plan_is_consumed_after_its_approval_and_not_in_the_future(
    consumed_at_ms: int,
) -> None:
    case = Case()
    await case.approve()
    with pytest.raises(ApprovalRefusal, match="consumption_time_invalid"):
        await _verify_consumed(case, consumed_at_ms, NOW + 10)


async def test_without_a_provider_the_directory_id_signs_in_itself() -> None:
    case = Case(provider="")
    await case.approve("usr:ann")
    assert (await case.verify()).person == "usr:ann"


PAGE: dict[str, Any] = {"client": "page", "mfa": None}
AGENT: dict[str, Any] = {"client": "agent-app", "mfa": None}
FRESH = {"here": True}


@pytest.mark.spec("ARBORA-OPS-R918.27")
@pytest.mark.parametrize(
    ("clients", "way", "asked", "refusal"),
    [
        # What a service asks for, decided on the page or with a second factor.
        ({"page"}, PAGE, None, None),
        ({"page"}, FRESH, None, None),
        # What an agent or a run asked for under the person's own login.
        ({"page"}, PAGE, "agent-app", None),
        ({"page"}, PAGE, "agent run", None),
        # What the person asked for on the page itself, or in an unknown way.
        ({"page"}, PAGE, "page", "second_factor_too_old"),
        ({"page"}, PAGE, "", "second_factor_too_old"),
        ({"page"}, FRESH, "page", None),
        # Each named client is a page of the person.
        ({"page", "phone"}, PAGE, "phone", "second_factor_too_old"),
        ({"page", "phone"}, PAGE, "agent run", None),
        # Another client, no client and a run decide nothing.
        ({"page"}, AGENT, None, "approval_client_unknown"),
        ({"page"}, AGENT, "agent run", "second_factor_too_old"),
        ({"page"}, {"mfa": None}, None, "approval_client_unknown"),
        # Without the setting only the second factor counts, for every request.
        ((), PAGE, None, "approval_client_unknown"),
        ((), PAGE, "agent-app", "second_factor_too_old"),
        ((), FRESH, None, None),
    ],
)
async def test_which_way_a_decision_counts(
    clients: Any, way: dict[str, Any], asked: str | None, refusal: str | None
) -> None:
    """The deployment has a provider, as in production; arbora's own sign-in names the
    person by the id of the directory."""
    case = Case(clients=clients)
    if asked is not None:
        case.propose_as("sub-ann", asked)
    subject = "usr:ann" if way.get("here") else "sub-ann"
    if refusal is None:
        await case.approve(subject, **way)
        assert (await case.verify()).person == "usr:ann"
        return
    with pytest.raises(ApprovalRefusal) as refused:
        await case.record(subject, **way)
    assert refused.value.reason == refusal and case.records.rows == {}


@pytest.mark.spec("ARBORA-OPS-R918.27")
async def test_an_agent_request_is_decided_also_beside_a_second_approver() -> None:
    case = Case(clients={"page"})
    case.directory.members["usr:bob"] = "local"
    case.propose_as("sub-ann", "agent run")
    await case.approve(**PAGE)
    assert (await case.verify()).person == "usr:ann"


@pytest.mark.spec("ARBORA-OPS-R918.27")
async def test_two_pages_do_not_approve_for_each_other() -> None:
    case = Case(clients={"page", "phone"})
    case.directory.members["usr:bob"] = "local"
    case.propose_as("sub-ann", "phone")
    with pytest.raises(ApprovalRefusal, match="SELF_APPROVAL") as refused:
        await case.record(**{"subject": "sub-ann", **PAGE})
    assert refused.value.reason == "another_approver_exists"


@pytest.mark.spec("ARBORA-OPS-R918.27")
async def test_a_client_taken_off_the_list_no_longer_supports_its_decisions() -> None:
    case = Case(clients={"page"})
    await case.approve(**PAGE)
    case.authority = ApprovalAuthority(
        case.directory, case.records, provider="idp", clients=frozenset({"other"})
    )
    assert await case.reason() == "approval_client_unknown"


@pytest.mark.spec("ARBORA-OPS-R918.27")
async def test_an_own_money_request_never_counts_as_an_agents() -> None:
    case = Case(clients={"page"})
    case.gate = Gate(frozenset({"operator"}), money=True)
    case.propose_as("sub-ann", "agent run")
    with pytest.raises(ApprovalRefusal, match="SELF_APPROVAL"):
        await case.record("sub-ann", **PAGE)


@pytest.mark.spec("ARBORA-OPS-R918.27")
async def test_a_provider_subject_is_never_read_as_a_directory_id() -> None:
    case = Case(clients={"page"})
    with pytest.raises(ApprovalRefusal, match="decider_not_linked"):
        await case.record("usr:ann", **PAGE)


async def test_a_digest_over_parts_has_no_ambiguous_border() -> None:
    assert length_delimited_digest("a", "bc") != length_delimited_digest("ab", "c")


async def test_an_expected_grant_that_another_request_wrote_first_is_an_error() -> None:
    """The write that lost the race reads back what is stored and does not go on."""
    stored: list[str] = []

    async def send(
        method: str, _params: dict[str, Any], _key: str | None = None
    ) -> Any:
        if method == "KvCas":
            stored.append('{"op": "b"}')
        return {"value": stored[0] if stored else None}

    with pytest.raises(ValueError, match="already uses"):
        await ExpectedGrants(send).write("action_approval:x", {"op": "a"})
