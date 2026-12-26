"""An engine double for approvals: leases that name their decider, and one check over them."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import SimpleNamespace
from typing import Any

from arbora.access.approval_decision import ApprovalAuthority, principal_fingerprint
from arbora.api.ops.approval_host import Approvals
from arbora.security.actor_context import SessionUse
from tests.access.test_approval_decision import Directory, Records
from tests.api.engine_replay import Replays


def _seen(row: Mapping[str, Any]) -> dict[str, Any]:
    """A lease as the engine answers it: without the tenant that it was asked for in."""
    return {name: value for name, value in row.items() if name != "tenant"}


class EngineLeases:
    """Control leases as the engine keeps them: it stamps the decider and the time."""

    #: The approval check over these leases, set by :meth:`checked`.
    check: Any

    @classmethod
    def checked(cls, clock: Callable[[], int], people: Any) -> Any:
        """Leases whose items are judged by the one check, for ``people`` and no gate."""
        leases = cls(clock)
        leases.check = approval_check(leases, people, gate=no_gate)
        return leases

    def __init__(self, clock: Callable[[], int]) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.clock = clock
        self.principal = "arbora"
        self.transitions: list[dict[str, Any]] = []
        self.replays = Replays()

    def by(self, principal: str) -> EngineLeases:
        """The same leases on a connection of ``principal``."""
        view = EngineLeases(self.clock)
        view.rows, view.transitions = self.rows, self.transitions
        view.principal, view.replays = principal, self.replays
        return view

    async def issue(self, **fields: Any) -> dict[str, Any]:
        if fields["lease_id"] in self.rows:
            return {"outcome": "collision"}
        self.rows[fields["lease_id"]] = {
            **fields,
            "status": "active",
            "revision": 1,
            "updated_at_ms": self.clock(),
        }
        return {"outcome": "issued"}

    async def get(self, *, tenant: str, lease_id: str) -> dict[str, Any] | None:
        row = self.rows.get(lease_id)
        return _seen(row) if row and row["tenant"] == tenant else None

    async def list(
        self, *, tenant: str, status: str, kind: str, **_kw: Any
    ) -> dict[str, Any]:
        wanted = (tenant, status, kind)
        rows = self.rows.values()
        return {
            "leases": [
                _seen(r)
                for r in rows
                if (r["tenant"], r["status"], r["kind"]) == wanted
            ]
        }

    async def transition(self, **request: Any) -> dict[str, Any]:
        return self.replays.answer(request, lambda: self._moved(request))

    def _moved(self, request: dict[str, Any]) -> dict[str, Any]:
        row = self.rows[request["lease_id"]]
        if (row["tenant"], row["revision"], row["status"]) != (
            request["tenant"],
            request["expected_revision"],
            "active",
        ):
            return {"outcome": "conflict", "lease": _seen(row)}
        self.transitions.append(request)
        row.update(
            status=request["to"],
            revision=row["revision"] + 1,
            decided_by=principal_fingerprint(self.principal),
            updated_at_ms=self.clock(),
        )
        return {"outcome": "applied"}


class Expected:
    """The process's own record of requests nothing else can compute."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    async def read(self, lease_id: str) -> dict[str, Any] | None:
        return self.rows.get(lease_id)

    async def write(self, lease_id: str, grant: Mapping[str, Any]) -> None:
        self.rows[lease_id] = dict(grant)


def directory_of(people: Mapping[str, tuple[str, ...]]) -> Directory:
    """A directory whose people sign in with their id and hold ``people``'s roles."""
    directory = Directory()
    directory.members = {}
    directory.users = [
        {"principal_id": who, "username": who, "kind": "human"}
        | {"status": "active", "roles": list(roles)}
        for who, roles in people.items()
    ]
    return directory


def approval_check(
    leases: EngineLeases,
    people: Mapping[str, tuple[str, ...]],
    *,
    gate: Callable[..., Any],
    plan_lease_kind: str = "arbora.plan",
    clients: frozenset[str] = frozenset(),
    runs: Any = None,
) -> SimpleNamespace:
    """One host's approval check over ``leases`` and ``people``, with all its parts."""
    directory, records, expected = directory_of(people), Records(), Expected()
    authority = ApprovalAuthority(directory, records, provider="", clients=clients)
    host = Approvals(
        authority,
        leases=leases,
        plan_lease_kind=plan_lease_kind,
        gate_reader=gate,
        expected=lambda _tenant: expected,  # type: ignore[arg-type,return-value]
        runs=runs,
        clock_ms=leases.clock,
    )
    return SimpleNamespace(
        authority=authority,
        host=host,
        directory=directory,
        records=records,
        expected=expected,
    )


async def no_gate(_op: str, _tenant: str) -> None:
    """A gate reader that gives no answer."""


def person_context(
    leases: EngineLeases, host: Any, principal: str, *roles: str, **facts: Any
) -> Any:
    """The operation context of a signed-in person with a fresh second factor."""
    caller = {
        "principal": principal,
        "tenant": "tenant:one",
        "roles": roles,
        "engine_claims": {"principal": principal},
        "principal_kind": "human",
        "delegated": False,
        "local_way": "",
        "in_person": False,
        "credential_kind": "session",
        "client": "",
        "own_request": True,
        "mfa_at_ms": leases.clock(),
        "session": SimpleNamespace(actor=SimpleNamespace(used_by=SessionUse.REQUEST)),
    }
    return SimpleNamespace(
        caller=SimpleNamespace(**{**caller, **facts}),
        client=SimpleNamespace(control_leases=leases.by(principal)),
        services={"now_ms": leases.clock},
        operation_services=SimpleNamespace(approvals=host),
    )
