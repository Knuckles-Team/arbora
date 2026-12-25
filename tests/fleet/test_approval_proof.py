"""One approval, one running call, one redemption (ARBORA-FLEET-R103)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.fleet.approval_proof_models import (
    ApprovedPlan,
    ProofRefused,
    RedeemRequest,
)
from arbora.core.settings import RuntimeConfig
from arbora.fleet.approval_proof import PROOF_LEASE_KIND, ApprovalProofs
from arbora.fleet.server_registry import ServerRegistration
from arbora.security.connector_identity import (
    ConnectorEntry,
    ConnectorIdentities,
    ConnectorIssuer,
)

pytestmark = [pytest.mark.spec("ARBORA-FLEET-R103.1")]

ISSUER = "https://cluster.example.test"
TENANT = "tenant-a"
URL = "http://files.example.test/mcp"
ARGUMENTS = {"path": "/tmp/report", "confirm": True}


def _entry(name: str = "files", **changes: Any) -> ConnectorEntry:
    fields = {
        "issuer": ISSUER,
        "subject": f"system:serviceaccount:connectors:{name}",
        "tenant": TENANT,
        "connector": name,
        "package": f"{name}-connector",
        "url": URL.replace("files", name),
        **changes,
    }
    return ConnectorEntry(**fields)


class Engine:
    """The control leases of the engine: create once, change by revision."""

    def __init__(self) -> None:
        self.records: dict[tuple[str, str], dict[str, Any]] = {}
        self.before_transition: Callable[[], None] = lambda: None

    async def issue(self, **request: Any) -> dict[str, Any]:
        key = (request["tenant"], request["lease_id"])
        if key in self.records:
            return {"outcome": "collision"}
        kept = json.loads(json.dumps(request))
        self.records[key] = {**kept, "status": "active", "revision": 1}
        return {"outcome": "issued"}

    async def get(self, *, tenant: str, lease_id: str) -> dict[str, Any] | None:
        await asyncio.sleep(0)
        found = self.records.get((tenant, lease_id))
        return json.loads(json.dumps(found)) if found else None

    async def transition(self, **request: Any) -> dict[str, Any]:
        self.before_transition()
        record = self.records[(request["tenant"], request["lease_id"])]
        if (
            record["status"] != "active"
            or record["revision"] != request["expected_revision"]
        ):
            return {"outcome": "conflict"}
        record.update(status=request["to"], revision=record["revision"] + 1)
        return {"outcome": "applied"}

    def proof(self) -> dict[str, Any]:
        (found,) = [r for r in self.records.values() if r["kind"] == PROOF_LEASE_KIND]
        return found


class Host:
    """One arbora process with two deployed connectors."""

    def __init__(self, engine: Engine | None = None) -> None:
        self.engine = engine or Engine()
        self.entries = {name: _entry(name) for name in ("files", "mail")}
        self.live = {
            name: ServerRegistration(
                name=name, url=entry.url, package=entry.package, kind="connector"
            )
            for name, entry in self.entries.items()
        }
        self.approval: Any = SimpleNamespace(
            person="person-7",
            subject="usr:ada",
            sole_approver=False,
            standing=False,
        )
        self.checked: list[ApprovedPlan] = []
        self.now_ms = 1_800_000_000_000
        self.proofs = ApprovalProofs(
            leases=self.engine,
            identities=ConnectorIdentities(
                (
                    ConnectorIssuer(
                        issuer=ISSUER, jwks_uri=f"{ISSUER}/keys", audience="redeem"
                    ),
                ),
                tuple(self.entries.values()),
                RuntimeConfig(),
            ),
            registration=self._registration,
            approved=self._approved,
            clock_ms=lambda: self.now_ms,
        )

    async def _registration(self, name: str) -> ServerRegistration | None:
        await asyncio.sleep(0)
        return self.live.get(name)

    async def _approved(self, plan: ApprovedPlan) -> Any:
        self.checked.append(plan)
        if self.approval is None:
            raise PermissionError("decided by its own proposer")
        return self.approval

    def opened(self, plan_ref: str = "arbora_plan:1", tool: str = "delete_file") -> Any:
        plan = ApprovedPlan(plan_ref, "action_approval:1", TENANT, "usr:bob", None)
        return self.proofs.opened(plan, "files", tool, ARGUMENTS, lifetime_s=320)


def _request(reference: str, **changes: Any) -> RedeemRequest:
    fields = {**json.loads(reference), "redemption_id": "try-1", **changes}
    return RedeemRequest(**fields)


async def _refused(host: Host, request: RedeemRequest, name: str = "files") -> None:
    with pytest.raises(ProofRefused) as refused:
        await host.proofs.redeem(host.entries[name], request)
    assert refused.value.code == "APPROVAL_REQUIRED"


@pytest.mark.asyncio
async def test_a_connector_learns_who_approved_exactly_once() -> None:
    host = Host()
    async with host.opened() as reference:
        assert set(json.loads(reference)) == {
            "approval_id",
            "tenant",
            "connector",
            "tool",
            "digest",
            "caller",
            "expires_at",
            "evidence",
        }
        kept = json.dumps(host.engine.proof())
        assert json.loads(reference)["evidence"] not in kept
        answer = await host.proofs.redeem(host.entries["files"], _request(reference))
        assert answer.as_result() == {
            "verdict": "approved",
            "approval_id": "action_approval:1",
            "redemption_id": "try-1",
            "approver": "usr:ada",
            "person": "person-7",
            "own_approval": False,
            "sole_approver_in_person": False,
            "standing_approval": False,
        }
        assert host.engine.proof()["status"] == "consumed"
        await _refused(host, _request(reference))
        await _refused(host, _request(reference, redemption_id="try-2"))
    assert [plan.plan_ref for plan in host.checked] == ["arbora_plan:1"]


@pytest.mark.asyncio
async def test_only_one_of_many_parallel_redemptions_gets_a_yes() -> None:
    host = Host()
    async with host.opened() as reference:
        answers = await asyncio.gather(
            *(
                host.proofs.redeem(host.entries["files"], _request(reference))
                for _ in range(20)
            ),
            return_exceptions=True,
        )
    assert sum(not isinstance(answer, Exception) for answer in answers) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changes",
    [
        {"tool": "delete_all"},
        {"digest": "0" * 64},
        {"caller": "usr:eve"},
        {"tenant": "tenant-b"},
        {"connector": "mail"},
        {"approval_id": "action_approval:2"},
        {"expires_at": "2099-01-01T00:00:00+00:00"},
        {"evidence": "x" * 43},
    ],
    ids=lambda changes: next(iter(changes)),
)
async def test_a_changed_field_names_no_proof_and_uses_none_up(
    changes: dict[str, str],
) -> None:
    host = Host()
    async with host.opened() as reference:
        await _refused(host, _request(reference, **changes))
        assert await host.proofs.redeem(host.entries["files"], _request(reference))


@pytest.mark.asyncio
async def test_another_connector_gets_the_same_refusal_as_for_an_unknown_proof() -> (
    None
):
    host = Host()
    async with host.opened() as reference:
        await _refused(host, _request(reference), name="mail")
        await _refused(host, _request(reference, approval_id="none"), name="mail")
        assert host.engine.proof()["status"] == "active"


@pytest.mark.asyncio
async def test_a_record_that_arbora_did_not_write_is_no_proof() -> None:
    host = Host()
    async with host.opened() as reference:
        genuine = host.engine.proof()
        planted = {
            **genuine["grant"],
            "approval_id": "action_approval:planted",
            "caller": "usr:eve",
        }
        # An ordinary writer of the engine can write a complete record of this kind.
        await host.engine.issue(
            tenant=TENANT, lease_id="planted", kind=PROOF_LEASE_KIND, grant=planted
        )
        await _refused(
            host,
            _request(
                reference, approval_id="action_approval:planted", caller="usr:eve"
            ),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        lambda record: record["grant"].update(caller="usr:eve"),
        lambda record: record["grant"].update(mark="0" * 64),
        lambda record: record["grant"].pop("mark"),
        lambda record: record["grant"].update(more="field"),
        lambda record: record.update(kind="arbora.plan"),
        lambda record: record.update(status="consumed"),
        lambda record: record.update(status="revoked"),
    ],
    ids=["field", "mark", "no mark", "more", "kind", "spent", "ended"],
)
async def test_a_changed_record_is_refused_and_stays_used_up(
    change: Callable[[dict[str, Any]], Any],
) -> None:
    host = Host()
    async with host.opened() as reference:
        record = host.engine.proof()
        before = json.loads(json.dumps(record))
        change(record)
        await _refused(host, _request(reference))
        host.engine.records.clear()
        await host.engine.issue(
            **{k: v for k, v in before.items() if k not in {"status", "revision"}}
        )
        await _refused(host, _request(reference))


@pytest.mark.asyncio
async def test_the_mark_belongs_to_one_record_and_one_process() -> None:
    first, second = Host(), Host()
    async with first.opened():
        record = first.engine.proof()
        grant = record["grant"]
        own, other = first.proofs, second.proofs
        assert own._mark(record["lease_id"], TENANT, grant) == grant["mark"]
        assert own._mark("another id", TENANT, grant) != grant["mark"]
        assert own._mark(record["lease_id"], "tenant-b", grant) != grant["mark"]
        assert other._mark(record["lease_id"], TENANT, grant) != grant["mark"]


@pytest.mark.asyncio
async def test_a_plan_without_the_approval_of_a_person_gives_no_yes() -> None:
    host = Host()
    host.approval = None
    async with host.opened() as reference:
        await _refused(host, _request(reference))
        host.approval = SimpleNamespace(
            person="p", subject="s", sole_approver=True, standing=False
        )
        await _refused(host, _request(reference))


@pytest.mark.asyncio
async def test_a_proof_ends_with_its_call() -> None:
    host = Host()
    async with host.opened() as reference:
        pass
    assert host.engine.proof()["status"] == "revoked"
    await _refused(host, _request(reference))
    with pytest.raises(RuntimeError, match="the call failed"):
        async with host.opened(plan_ref="arbora_plan:2") as reference:
            raise RuntimeError("the call failed")
    await _refused(host, _request(reference))


@pytest.mark.asyncio
async def test_a_call_that_ends_during_the_redemption_gets_no_yes() -> None:
    host = Host()
    scope = host.opened()
    reference = await scope.__aenter__()
    asked = asyncio.create_task(
        host.proofs.redeem(host.entries["files"], _request(reference))
    )
    await asyncio.sleep(0)
    await scope.__aexit__(None, None, None)
    with pytest.raises(ProofRefused):
        await asked


@pytest.mark.asyncio
async def test_a_restart_voids_every_open_proof() -> None:
    host = Host()
    async with host.opened() as reference:
        restarted = Host(host.engine)
        await _refused(restarted, _request(reference))
        with pytest.raises(ProofRefused, match="APPROVAL_REQUIRED"):
            async with restarted.opened():
                pytest.fail("one plan gets one proof")


@pytest.mark.asyncio
async def test_a_proof_expires() -> None:
    host = Host()
    async with host.opened() as reference:
        host.now_ms += 320_000
        await _refused(host, _request(reference))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"desired": "disabled"},
        {"url": "http://elsewhere.example.test/mcp"},
        {"package": "another"},
        {"kind": "pending"},
        None,
    ],
    ids=["disabled", "url", "package", "kind", "removed"],
)
async def test_only_the_deployed_and_enabled_connector_gets_and_redeems_a_proof(
    change: dict[str, Any] | None,
) -> None:
    host = Host()
    deployed = host.live["files"]
    changed = deployed.model_copy(update=change) if change else None

    def swap() -> None:
        host.live["files"] = changed  # type: ignore[assignment]

    host.live["files"] = changed  # type: ignore[assignment]
    with pytest.raises(ProofRefused) as refused:
        async with host.opened():
            pytest.fail("no proof for another server")
    assert refused.value.code == "POLICY_DENIED"
    assert not host.engine.records
    # A change after the proof was used up, and before the answer, still refuses.
    host.live["files"] = deployed
    async with host.opened() as reference:
        host.engine.before_transition = swap
        await _refused(host, _request(reference))
        assert host.engine.proof()["status"] == "consumed"


@pytest.mark.asyncio
async def test_an_engine_that_does_not_answer_is_a_no() -> None:
    host = Host()

    def broken() -> None:
        raise ConnectionError("engine gone")

    async with host.opened() as reference:
        host.engine.before_transition = broken
        await _refused(host, _request(reference))
        host.engine.before_transition = lambda: None
        await _refused(host, _request(reference))
