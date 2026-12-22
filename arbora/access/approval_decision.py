"""Whether an approval counts: the one function every reader asks (ARBORA-OPS-R918.15).

An approval counts when all of this holds at the moment it is used:

* the lease holds exactly the grant arbora expects, no more and no less;
* the engine recorded who decided, and the process recorded the same decision before it, in
  a record the engine reserves for its System identity;
* the decider is one active person of the engine's directory who may approve under the gate
  as it is now;
* the decider is not the proposer, except for the sole approver in person (R918.12).

Only top-level fields of the lease are read: a grant is written by whoever filed it. Anything
missing, unreadable or ambiguous is a refusal that names the next step, never a pass.
"""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from arbora.access.approval_leases import ACTION_APPROVAL_KIND

__all__ = [
    "DECISION_KIND",
    "ApprovalAuthority",
    "ApprovalRefusal",
    "Approved",
    "DecisionRecords",
    "Gate",
    "IdentityReader",
    "lease_refusal",
    "length_delimited_digest",
    "principal_fingerprint",
]

#: The record kind of a decision, reserved by the engine (MEDULLA-IDENTITY-R760.8).
DECISION_KIND = "ApprovalReauth"
#: How recent the second factor of a sole approver must be when the engine decides.
FRESH_MS = 300_000
#: Fields the engine owns on the lease; a grant that carries one is never genuine.
LIFECYCLE_FIELDS = frozenset(
    {
        "decided_by",
        "expires_at_ms",
        "hard_expires_at_ms",
        "issued_at_ms",
        "lease_id",
        "revision",
        "status",
        "updated_at_ms",
    }
)
_PAGE = 100
_MAX_PAGES = 100

_CLAIM = "arbora-identity claim"
_LINK = "arbora-identity link-claim, or arbora-identity add-approver"
_ADD = "arbora-identity add-approver"
_READ = "the scope identity:read for arbora's process identity"
_GUARD = (
    "an engine release that reports ApprovalReauth among its protected record kinds"
)
_GUARD_READ = "the scope observe:read for arbora's process identity"
_AGAIN = "ask again: request the operation without a plan_ref and approve the new item"


class ApprovalRefusal(Exception):
    """Why an approval does not count, and what to do about it."""

    def __init__(self, code: str, reason: str, next_step: str = _AGAIN) -> None:
        super().__init__(f"{code}: {reason}")
        self.code, self.reason, self.next_step = code, reason, next_step

    def details(self) -> dict[str, str]:
        return {"reason": self.reason, "next_step": self.next_step}


@dataclass(frozen=True, slots=True)
class Approved:
    """The verified decision: the directory person, when, and whether it was their own."""

    #: The person's id in the engine's directory.
    person: str
    #: The person's readable name there.
    name: str
    #: The verified principal whose fingerprint the engine recorded.
    subject: str
    decided_at_ms: int
    sole_approver: bool


@dataclass(frozen=True, slots=True)
class _Person:
    id: str
    name: str
    roles: frozenset[str]


@dataclass(frozen=True, slots=True)
class Gate:
    """Who may approve, as the gate stands now."""

    approver_roles: frozenset[str]
    two_person: bool = False
    #: A money plan: its own proposer approves only as the one active person of the tenant.
    money: bool = False


class IdentityReader(Protocol):
    """Reads the engine's directory as the process identity."""

    async def read(
        self,
        tenant: str,
        family: str,
        op: str,
        request: Mapping[str, Any] | None,
        *,
        expect: str,
    ) -> Any: ...


class DecisionRecords(Protocol):
    """Records only the process identity can write and the engine guards."""

    async def guarded(self, tenant: str) -> bool:
        """Whether the engine says that it reserves these records for its System identity."""
        ...

    async def create(
        self, tenant: str, node_id: str, properties: Mapping[str, Any]
    ) -> None: ...

    async def read(self, tenant: str, node_id: str) -> Mapping[str, Any] | None: ...


def principal_fingerprint(principal: str) -> str:
    """The form in which the engine records a principal on a lease."""
    return "principal:sha256:" + hashlib.sha256(principal.encode()).hexdigest()


def length_delimited_digest(*parts: str) -> str:
    """One digest over ``parts``; no choice of their content makes two lists equal."""
    digest = hashlib.sha256()
    for part in parts:
        raw = part.encode()
        digest.update(len(raw).to_bytes(8, "big") + raw)
    return digest.hexdigest()


def _deadline(lease: Mapping[str, Any]) -> int:
    try:
        return min(int(lease["expires_at_ms"]), int(lease["hard_expires_at_ms"]))
    except (KeyError, TypeError, ValueError):
        return 0


def lease_refusal(lease: Any, now_ms: int) -> ApprovalRefusal | None:
    """The refusal the lease itself states: absent, pending, denied or expired.

    ``None`` says only that it was closed in time. Whether it counts is
    :meth:`ApprovalAuthority.verify`.
    """
    if not isinstance(lease, Mapping) or lease.get("kind") != ACTION_APPROVAL_KIND:
        return ApprovalRefusal("APPROVAL_REQUIRED", "approval_absent")
    status = lease.get("status")
    if status == "revoked":
        return ApprovalRefusal("APPROVAL_DENIED", "approval_denied")
    if status not in {"active", "consumed"} or now_ms >= _deadline(lease):
        return ApprovalRefusal("PLAN_EXPIRED", "approval_expired")
    if status == "active":
        return ApprovalRefusal(
            "APPROVAL_REQUIRED", "approval_pending", "approvals.decide"
        )
    return None


def _grant_refusal(
    lease: Mapping[str, Any], expected: Mapping[str, Any] | None
) -> ApprovalRefusal | None:
    grant = lease.get("grant")
    if expected is None:
        return ApprovalRefusal("APPROVAL_REQUIRED", "approval_not_verifiable")
    if not isinstance(grant, Mapping) or LIFECYCLE_FIELDS & set(grant):
        return ApprovalRefusal("PLAN_MISMATCH", "approval_content_invalid")
    if dict(grant) != dict(expected):
        return ApprovalRefusal("PLAN_MISMATCH", "approval_content_changed")
    return None


def _undecided_refusal(lease: Mapping[str, Any], now_ms: int) -> ApprovalRefusal | None:
    """A decision is recorded only for an item that still waits for one."""
    refusal = lease_refusal(lease, now_ms)
    if refusal is None:
        return ApprovalRefusal("ALREADY_DECIDED", "already_decided")
    return None if refusal.reason == "approval_pending" else refusal


def _record_id(tenant: str, lease_id: str, decided_by: str, revision: int) -> str:
    key = length_delimited_digest(lease_id, decided_by, str(revision))
    return f"approval-reauth:{tenant}:{key}"


def _active_people(rows: Iterable[Mapping[str, Any]]) -> dict[str, _Person]:
    people = {}
    for row in rows:
        if row.get("kind") == "human" and row.get("status") == "active":
            who = str(row["principal_id"])
            name = str(row.get("display_name") or row.get("username") or who)
            people[who] = _Person(who, name, frozenset(row.get("roles") or ()))
    return people


class ApprovalAuthority:
    """Records a person's decision before the engine takes it, and verifies it at use."""

    def __init__(
        self, identity: IdentityReader, records: DecisionRecords, *, provider: str
    ) -> None:
        self._identity = identity
        self._records = records
        #: The one provider whose tokens this deployment admits; empty when the engine's
        #: own directory signs people in.
        self._provider = provider

    # -- the directory ---------------------------------------------------------------

    async def _read(
        self,
        tenant: str,
        what: tuple[str, str, str],
        request: Mapping[str, Any] | None = None,
    ) -> Any:
        family, op, expect = what
        try:
            return await self._identity.read(tenant, family, op, request, expect=expect)
        except Exception as error:
            if getattr(error, "code", "") == "IDENTITY_NOT_INITIALIZED":
                raise ApprovalRefusal(
                    "APPROVAL_REQUIRED", "directory_not_claimed", _CLAIM
                ) from error
            raise ApprovalRefusal(
                "APPROVAL_REQUIRED", "directory_unreadable", _READ
            ) from error

    async def _linked(self, tenant: str, subject: str) -> dict[str, str]:
        """The directory person each registered provider links ``subject`` to."""
        if not self._provider:
            return {"": subject}
        found: dict[str, str] = {}
        for row in await self._read(tenant, ("idp", "list", "idps")) or ():
            name = str(row.get("idp_id"))
            link = await self._read(
                tenant, _RESOLVE_LINK, {"idp_id": name, "subject": subject}
            )
            person = link.get("principal_id") if isinstance(link, Mapping) else None
            if person:
                found[name] = str(person)
        return found

    async def _require_guard(self, tenant: str) -> None:
        """Refuse while the engine does not reserve the decision records."""
        try:
            guarded = await self._records.guarded(tenant)
        except Exception as error:
            raise ApprovalRefusal(
                "APPROVAL_REQUIRED", "record_guard_unreadable", _GUARD_READ
            ) from error
        if guarded is not True:
            raise ApprovalRefusal("APPROVAL_REQUIRED", "record_guard_absent", _GUARD)

    async def _people(self, tenant: str) -> dict[str, _Person]:
        """Every active person of the directory, by id."""
        people: dict[str, _Person] = {}
        after: str | None = None
        for _ in range(_MAX_PAGES):
            rows = await self._read(
                tenant, ("user", "list", "users"), {"after": after, "limit": _PAGE}
            )
            people |= _active_people(rows or ())
            if len(rows or ()) < _PAGE:
                return people
            after = str(rows[-1]["principal_id"])
        raise ApprovalRefusal("APPROVAL_REQUIRED", "directory_unreadable", _READ)

    async def _approvers(
        self,
        tenant: str,
        roles: Collection[str],
        people: Mapping[str, _Person],
    ) -> frozenset[str]:
        """The active people who hold one of ``roles``, directly or through a group."""
        wanted = set(roles)
        found = {who for who, person in people.items() if person.roles & wanted}
        groups = await self._read(tenant, ("access", "list_groups", "groups"))
        for group in groups or ():
            if wanted & set(group.get("roles") or ()):
                found |= set(group.get("members") or {}) & set(people)
        return frozenset(found)

    # -- the decision ----------------------------------------------------------------

    async def _admit(
        self, tenant: str, subject: str, proposer: str, gate: Gate
    ) -> tuple[_Person, bool]:
        """``(person, own)`` when ``subject`` may approve now, else a refusal."""
        if gate.two_person:
            raise ApprovalRefusal("APPROVAL_REQUIRED", "two_people_not_recordable")
        links = await self._linked(tenant, subject)
        people = await self._people(tenant)
        # A subject that more than one provider links is ambiguous and is no one.
        who = links.get(self._provider, "") if len(links) == 1 else ""
        person = people.get(who)
        if person is None:
            raise ApprovalRefusal("APPROVAL_REQUIRED", "decider_not_linked", _LINK)
        approvers = await self._approvers(tenant, gate.approver_roles, people)
        if person.id not in approvers:
            raise ApprovalRefusal("APPROVAL_REQUIRED", "decider_not_approver", _ADD)
        # Any link of the proposer to this person makes the request the person's own.
        own = (
            subject == proposer
            or person.id in (await self._linked(tenant, proposer)).values()
        )
        alone = frozenset(people) if gate.money else approvers
        if own and alone != {person.id}:
            raise ApprovalRefusal(
                "SELF_APPROVAL", "another_approver_exists", "approvals.decide"
            )
        return person, own

    async def record(
        self,
        lease: Mapping[str, Any],
        *,
        tenant: str,
        subject: str,
        proposer: str,
        gate: Gate,
        expected: Mapping[str, Any] | None,
        mfa_at_ms: int | None,
        now_ms: int,
    ) -> Approved:
        """Record that ``subject`` is about to approve ``lease`` as it stands now.

        The caller moves the lease afterwards, as the person. The record names one
        revision, so it supports exactly that step and nothing later.
        """
        refusal = _grant_refusal(lease, expected) or _undecided_refusal(lease, now_ms)
        if refusal is not None:
            raise refusal
        await self._require_guard(tenant)
        person, own = await self._admit(tenant, subject, proposer, gate)
        fresh = mfa_at_ms is not None and 0 <= now_ms - mfa_at_ms <= FRESH_MS
        if own and not fresh:
            raise ApprovalRefusal(
                "SELF_APPROVAL", "second_factor_too_old", "sign in again"
            )
        revision = int(lease["revision"])
        lease_id = str(lease["lease_id"])
        node_id = _record_id(tenant, lease_id, principal_fingerprint(subject), revision)
        properties = {
            "type": DECISION_KIND,
            "node_type": DECISION_KIND,
            "tenant": tenant,
            "approval_id": lease_id,
            "revision": revision,
            "decision": "approved",
            "provider": self._provider,
            "subject": subject,
            "approver": person.id,
            "own_request": own,
            "mfa_at_ms": mfa_at_ms if own else None,
        }
        await self._records.create(tenant, node_id, properties)
        if _fields(await self._records.read(tenant, node_id), properties) != properties:
            raise ApprovalRefusal("APPROVAL_REQUIRED", "decision_record_differs")
        return Approved(person.id, person.name, subject, now_ms, own)

    async def verify(
        self,
        lease: Any,
        *,
        tenant: str,
        proposer: str,
        gate: Gate,
        expected: Mapping[str, Any] | None,
        now_ms: int,
        consumed_at_ms: int | None = None,
    ) -> Approved:
        """The decision of ``lease`` when it counts now.

        ``consumed_at_ms`` is the engine's own time at which the approved plan was
        consumed. A call that is still running after the approval's window is judged by
        that time; the person, the group and the gate are judged now in every case.

        Raises:
            ApprovalRefusal: it does not, with the reason and the next step.
        """
        at_ms = now_ms if consumed_at_ms is None else min(consumed_at_ms, now_ms)
        refusal = lease_refusal(lease, at_ms) or _grant_refusal(lease, expected)
        if refusal is not None:
            raise refusal
        await self._require_guard(tenant)
        record = await self._decision_of(lease, tenant)
        person, own = await self._admit(tenant, str(record["subject"]), proposer, gate)
        if record["approver"] != person.id or record["own_request"] is not own:
            raise ApprovalRefusal("APPROVAL_REQUIRED", "decider_changed")
        decided_at_ms = int(lease.get("updated_at_ms") or 0)
        if own and not 0 <= decided_at_ms - int(record["mfa_at_ms"] or 0) <= FRESH_MS:
            raise ApprovalRefusal("SELF_APPROVAL", "second_factor_too_old")
        return Approved(
            person.id, person.name, str(record["subject"]), decided_at_ms, own
        )

    async def _decision_of(
        self, lease: Mapping[str, Any], tenant: str
    ) -> Mapping[str, Any]:
        """The process's record of exactly the step the engine took on ``lease``."""
        decided_by = str(lease.get("decided_by") or "")
        lease_id, before = str(lease["lease_id"]), int(lease["revision"]) - 1
        if not decided_by:
            raise ApprovalRefusal("APPROVAL_REQUIRED", "decider_unknown")
        found = await self._records.read(
            tenant, _record_id(tenant, lease_id, decided_by, before)
        )
        expected = {
            "tenant": tenant,
            "approval_id": lease_id,
            "revision": before,
            "decision": "approved",
            "provider": self._provider,
        }
        if found is None or _fields(found, expected) != expected:
            raise ApprovalRefusal("APPROVAL_REQUIRED", "decider_unknown")
        if principal_fingerprint(str(found.get("subject"))) != decided_by:
            raise ApprovalRefusal("APPROVAL_REQUIRED", "decider_unknown")
        return found


_RESOLVE_LINK = ("idp", "resolve_link", "linked_principal")


def _fields(found: Mapping[str, Any] | None, like: Mapping[str, Any]) -> dict[str, Any]:
    return {name: (found or {}).get(name) for name in like}
