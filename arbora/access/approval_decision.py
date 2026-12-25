"""Whether an approval counts: the one function every reader asks (ARBORA-OPS-R918.15).

An approval counts when all of this holds at the moment it is used:

* the lease holds exactly the grant arbora expects, no more and no less;
* the engine recorded who decided, and the process recorded the same decision before it, in
  a record the engine reserves for its System identity;
* the decider is one active person of the engine's directory who may approve under the gate
  as it is now;
* the proposer is an entry of that directory too, or a service arbora verified;
* the decision came over a client of the operator's choice, or with a fresh second factor;
* the decider did not ask for it, or an agent asked under their login (R918.27), or they are
  the sole approver in person (R918.12).

Only top-level fields of the lease are read: a grant is written by whoever filed it. Anything
missing, unreadable or ambiguous is a refusal that names the next step, never a pass.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from arbora.access.approval_clients import way_refusal
from arbora.access.approval_leases import ACTION_APPROVAL_KIND
from arbora.access.approval_refusal import ApprovalRefusal
from arbora.access.shown_payment import require_readable_payment

__all__ = [
    "grant_refusal",
    "DECISION_KIND",
    "ApprovalAuthority",
    "ApprovalRefusal",
    "Approved",
    "DecisionRecords",
    "Gate",
    "IdentityReader",
    "Way",
    "is_directory_id",
    "SERVICE_PROPOSER",
    "lease_refusal",
    "length_delimited_digest",
    "AUTO_APPROVED",
    "principal_fingerprint",
]

#: The record kind of a decision, reserved by the engine (MEDULLA-IDENTITY-R760.8).
DECISION_KIND = "ApprovalReauth"
#: ``decision`` of a record that no person made.
AUTO_APPROVED = "auto_approved"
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
#: How the engine writes a principal it recorded; never the name of one.
_FINGERPRINT = "principal:sha256:"
#: ``proposer_kind`` of a grant whose proposer arbora verified as a service or an agent.
SERVICE_PROPOSER = "service"
_PAGE = 100
_MAX_PAGES = 100

_CLAIM = "arbora-identity setup"
_LINK = "arbora-identity link-claim, or arbora-identity add-approver"
_ADD = "arbora-identity add-approver"
_READ = "the scope identity:read for arbora's process identity"
_GUARD = (
    "an engine release that reports ApprovalReauth among its protected record kinds"
)
_GUARD_READ = "the scope observe:read for arbora's process identity"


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
    #: They asked for it as well; the rules for an own request were met in person.
    sole_approver: bool
    #: ``person``, or ``bypass`` when arbora approved in the person's place.
    way: str = "person"

    @property
    def standing(self) -> bool:
        """Whether the person approved such calls beforehand and looked at none."""
        return self.way == "bypass"

    @property
    def own_request(self) -> bool:
        """Whether nobody but the one who asked stands behind the approval."""
        return self.sole_approver or self.standing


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


@dataclass(frozen=True, slots=True)
class Way:
    """How a decision came in, from the one verified request that carried it."""

    #: The client of the token, or empty for a session of arbora's own sign-in.
    client: str = ""
    #: The subject is an id of the directory: arbora's own sign-in, or a door that looked up
    #: the person of a provider's token (:func:`is_directory_id`). Never read from its text.
    here: bool = False
    mfa_at_ms: int | None = None

    def fresh(self, at_ms: int) -> bool:
        return self.mfa_at_ms is not None and 0 <= at_ms - self.mfa_at_ms <= FRESH_MS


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

    async def newest_auto(
        self, tenant: str, person: str, since_ms: int, limit: int
    ) -> list[dict[str, Any]]:
        """The newest records of what arbora approved for ``person``, at most ``limit``."""
        ...


def principal_fingerprint(principal: str) -> str:
    """The form in which the engine records a principal on a lease."""
    return _FINGERPRINT + hashlib.sha256(principal.encode()).hexdigest()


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


def grant_refusal(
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


def _input_refusal(
    lease: Any, tenant: str, proposer: str, expected: Mapping[str, Any] | None
) -> ApprovalRefusal | None:
    """Refuse a check whose own inputs do not say whose request this is."""
    if isinstance(lease, Mapping) and lease.get("tenant", tenant) != tenant:
        return ApprovalRefusal("APPROVAL_REQUIRED", "approval_absent")
    named = proposer if expected is None else expected.get("proposer")
    if not proposer or proposer.startswith(_FINGERPRINT) or named != proposer:
        return ApprovalRefusal("APPROVAL_REQUIRED", "proposer_unknown")
    return None


def _judged_at(
    lease: Mapping[str, Any], now_ms: int, consumed_at_ms: int | None
) -> int:
    """The time the window is judged by: now, or when the plan was consumed.

    A plan is consumed after its approval and not in the future; any other time refuses.
    """
    if consumed_at_ms is None:
        return now_ms
    if not 0 < int(lease.get("updated_at_ms") or 0) <= consumed_at_ms <= now_ms:
        raise ApprovalRefusal("PLAN_EXPIRED", "consumption_time_invalid")
    return consumed_at_ms


def _window_refusal(
    lease: Any, now_ms: int, consumed_at_ms: int | None
) -> ApprovalRefusal | None:
    """The refusal the lease states now, or for a closed one at its time of use."""
    closed = isinstance(lease, Mapping) and lease.get("status") == "consumed"
    at_ms = _judged_at(lease, now_ms, consumed_at_ms) if closed else now_ms
    return lease_refusal(lease, at_ms)


def _undecided_refusal(lease: Mapping[str, Any], now_ms: int) -> ApprovalRefusal | None:
    """A decision is recorded only for an item that still waits for one."""
    refusal = lease_refusal(lease, now_ms)
    if refusal is None:
        return ApprovalRefusal("ALREADY_DECIDED", "already_decided")
    return None if refusal.reason == "approval_pending" else refusal


def _require(*checks: Callable[[], ApprovalRefusal | None]) -> None:
    """Run the checks in order and raise the first refusal."""
    for check in checks:
        refusal = check()
        if refusal is not None:
            raise refusal


def _record_id(tenant: str, lease_id: str, decided_by: str, revision: int) -> str:
    key = length_delimited_digest(lease_id, decided_by, str(revision))
    return f"approval-reauth:{tenant}:{key}"


def _auto_id(tenant: str, ref: str) -> str:
    return f"approval-auto:{tenant}:{length_delimited_digest(ref)}"


@dataclass(frozen=True, slots=True)
class _Directory:
    """One reading of the engine's directory."""

    #: The active people by id.
    people: Mapping[str, _Person]
    #: Every entry, whatever its kind or state.
    ids: frozenset[str]


def _active_people(rows: Iterable[Mapping[str, Any]]) -> dict[str, _Person]:
    people = {}
    for row in rows:
        if row.get("kind") == "human" and row.get("status") == "active":
            who = str(row["principal_id"])
            name = str(row.get("display_name") or row.get("username") or who)
            people[who] = _Person(who, name, frozenset(row.get("roles") or ()))
    return people


def _require_decidable(gate: Gate, expected: Mapping[str, Any]) -> None:
    """Refuse what no single person can decide, and a payment that nobody can read."""
    if gate.two_person:
        raise ApprovalRefusal("APPROVAL_REQUIRED", "two_people_not_recordable")
    if gate.money:
        require_readable_payment(expected)


class ApprovalAuthority:
    """Records a person's decision before the engine takes it, and verifies it at use."""

    def __init__(
        self,
        identity: IdentityReader,
        records: DecisionRecords,
        *,
        provider: str,
        clients: frozenset[str] = frozenset(),
    ) -> None:
        #: The clients through which a decision counts; empty asks for a second factor.
        self._clients = clients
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

    async def _directory(self, tenant: str) -> _Directory:
        """Every entry of the directory; an incomplete list refuses."""
        people: dict[str, _Person] = {}
        ids: set[str] = set()
        after: str | None = None
        for _ in range(_MAX_PAGES):
            rows = await self._read(
                tenant, ("user", "list", "users"), {"after": after, "limit": _PAGE}
            )
            people |= _active_people(rows or ())
            ids |= {str(row["principal_id"]) for row in rows or ()}
            if len(rows or ()) < _PAGE:
                return _Directory(people, frozenset(ids))
            after = str(rows[-1]["principal_id"])
        raise ApprovalRefusal("APPROVAL_REQUIRED", "directory_unreadable", _READ)

    async def _is_own(
        self,
        tenant: str,
        person: _Person,
        expected: Mapping[str, Any],
        directory: _Directory,
    ) -> bool:
        """Whether the request is the person's own, by directory entry only.

        A proposer without an entry is another one only when arbora itself verified it as
        a service; a person must have one.
        """
        proposer = str(expected["proposer"])
        links = await self._linked(tenant, proposer)
        entries = ({proposer} | set(links.values())) & directory.ids
        if not entries and expected.get("proposer_kind") != SERVICE_PROPOSER:
            raise ApprovalRefusal("APPROVAL_REQUIRED", "proposer_not_linked", _LINK)
        return person.id in entries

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

    async def require_approver(self, tenant: str, roles: Collection[str]) -> None:
        """Refuse when no active person of ``tenant`` holds one of ``roles``."""
        await self._require_guard(tenant)
        directory = await self._directory(tenant)
        if not await self._approvers(tenant, roles, directory.people):
            raise ApprovalRefusal("APPROVAL_REQUIRED", "approver_absent", _ADD)

    async def person_of(self, tenant: str, subject: str, *, here: bool) -> str | None:
        """The active person that ``subject`` names, by the rule for who decides."""
        who = await self._entry(tenant, subject, here)
        return who if who in (await self._directory(tenant)).people else None

    # -- what arbora approves in a person's place (ARBORA-OPS-R918.29) ----------------

    async def record_auto(
        self, tenant: str, ref: str, facts: Mapping[str, Any]
    ) -> None:
        """Record once that arbora approves ``ref`` by itself, or refuse."""
        await self._require_guard(tenant)
        node_id = _auto_id(tenant, ref)
        properties = {
            **facts,
            "type": DECISION_KIND,
            "node_type": DECISION_KIND,
            "tenant": tenant,
            "approval_id": ref,
            "decision": AUTO_APPROVED,
        }
        await self._records.create(tenant, node_id, properties)
        if _fields(await self._records.read(tenant, node_id), properties) != properties:
            raise ApprovalRefusal("APPROVAL_REQUIRED", "decision_record_differs")

    async def auto_of(self, tenant: str, ref: str) -> Mapping[str, Any] | None:
        """The record of ``ref`` when arbora approved it by itself."""
        await self._require_guard(tenant)
        found = await self._records.read(tenant, _auto_id(tenant, ref))
        wanted = {"tenant": tenant, "approval_id": ref, "decision": AUTO_APPROVED}
        return found if _fields(found, wanted) == wanted else None

    async def auto_records(
        self, tenant: str, person: str, *, since_ms: int, limit: int
    ) -> list[dict[str, Any]]:
        """What arbora approved by itself for ``person``, the newest first."""
        await self._require_guard(tenant)
        return await self._records.newest_auto(tenant, person, since_ms, limit)

    # -- the decision ----------------------------------------------------------------

    def _request_facts(self, _expected: Mapping[str, Any] | None) -> dict[str, Any]:
        """What a decision record says about the request itself; the engine keeps it."""
        return {}

    async def _entry(self, tenant: str, subject: str, here: bool) -> str:
        """The directory id of who decides, or empty."""
        if here:
            return subject
        links = await self._linked(tenant, subject)
        # A subject that more than one provider links is ambiguous and is no one.
        return links.get(self._provider, "") if len(links) == 1 else ""

    def _asked_apart(self, expected: Mapping[str, Any], gate: Gate, way: Way) -> bool:
        """Whether an own request came through an agent and is no money operation.

        Each approval client is a page of the person, so a request over any of them is
        their own, and one whose origin is unknown counts as such.
        """
        by_agent = expected.get("asked_over") not in {None, "", *self._clients}
        return by_agent and way.client in self._clients and not gate.money

    async def _admit(
        self,
        tenant: str,
        subject: str,
        expected: Mapping[str, Any],
        gate: Gate,
        way: Way,
        at_ms: int,
    ) -> tuple[_Person, bool]:
        """``(person, own)`` when ``subject`` may approve this way, else a refusal."""
        _require_decidable(gate, expected)
        who = await self._entry(tenant, subject, way.here)
        directory = await self._directory(tenant)
        person = directory.people.get(who)
        if person is None:
            raise ApprovalRefusal("APPROVAL_REQUIRED", "decider_not_linked", _LINK)
        approvers = await self._approvers(tenant, gate.approver_roles, directory.people)
        if person.id not in approvers:
            raise ApprovalRefusal("APPROVAL_REQUIRED", "decider_not_approver", _ADD)
        own = await self._is_own(tenant, person, expected, directory)
        same_way = own and not self._asked_apart(expected, gate, way)
        alone = frozenset(directory.people) if gate.money else approvers
        if same_way and alone != {person.id}:
            raise ApprovalRefusal(
                "SELF_APPROVAL", "another_approver_exists", "approvals.decide"
            )
        _require(
            lambda: way_refusal(
                self._clients, way.client, fresh=way.fresh(at_ms), same_way=same_way
            )
        )
        return person, own

    async def admit(
        self,
        lease: Mapping[str, Any],
        *,
        tenant: str,
        subject: str,
        proposer: str,
        gate: Gate,
        expected: Mapping[str, Any] | None,
        way: Way,
        now_ms: int,
    ) -> tuple[_Person, bool]:
        """Who ``subject`` is and whether the request is their own; writes nothing.

        Raises:
            ApprovalRefusal: ``subject`` can not approve ``lease`` this way now.
        """
        _require(
            lambda: _input_refusal(lease, tenant, proposer, expected),
            lambda: grant_refusal(lease, expected),
            lambda: _undecided_refusal(lease, now_ms),
        )
        await self._require_guard(tenant)
        return await self._admit(tenant, subject, expected or {}, gate, way, now_ms)

    async def record(
        self,
        lease: Mapping[str, Any],
        *,
        tenant: str,
        subject: str,
        proposer: str,
        gate: Gate,
        expected: Mapping[str, Any] | None,
        way: Way,
        now_ms: int,
    ) -> Approved:
        """Record that ``subject`` is about to approve ``lease`` as it stands now.

        The caller moves the lease afterwards, as the person. The record names one
        revision, so it supports exactly that step and nothing later.
        """
        person, own = await self.admit(
            lease,
            tenant=tenant,
            subject=subject,
            proposer=proposer,
            gate=gate,
            expected=expected,
            way=way,
            now_ms=now_ms,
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
            "provider": "" if way.here else self._provider,
            "client": way.client,
            "subject": subject,
            "approver": person.id,
            "own_request": own,
            "mfa_at_ms": way.mfa_at_ms,
            **self._request_facts(expected),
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
        _require(
            lambda: _input_refusal(lease, tenant, proposer, expected),
            lambda: _window_refusal(lease, now_ms, consumed_at_ms),
            lambda: grant_refusal(lease, expected),
        )
        await self._require_guard(tenant)
        facts = self._request_facts(expected)
        record = await self._decision_of(lease, tenant, facts)
        decided_at_ms = int(lease.get("updated_at_ms") or 0)
        person, own = await self._admit(
            tenant,
            str(record["subject"]),
            expected or {},
            gate,
            _way_of(record),
            decided_at_ms,
        )
        if record["approver"] != person.id or record["own_request"] is not own:
            raise ApprovalRefusal("APPROVAL_REQUIRED", "decider_changed")
        return Approved(
            person.id, person.name, str(record["subject"]), decided_at_ms, own
        )

    def _of_ours(self, record: Any) -> Any:
        """``record`` when its subject is named here or by the configured provider."""
        known = (record or {}).get("provider") in ("", self._provider)
        return record if known else None

    async def _decision_of(
        self, lease: Mapping[str, Any], tenant: str, facts: Mapping[str, Any]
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
            **facts,
        }
        found = self._of_ours(found)
        if found is None or _fields(found, expected) != expected:
            raise ApprovalRefusal("APPROVAL_REQUIRED", "decider_unknown")
        if principal_fingerprint(str(found.get("subject"))) != decided_by:
            raise ApprovalRefusal("APPROVAL_REQUIRED", "decider_unknown")
        return found


def is_directory_id(session: Any, subject: str) -> bool:
    """Whether the door that verified ``session`` looked ``subject`` up in the directory.

    Only that lookup sets ``person_id`` (ARBORA-IDENTITY-R009.3). A provider's subject that
    merely looks like an id has none.
    """
    found = getattr(getattr(session, "actor", None), "person_id", "")
    return bool(found) and found == subject


def _way_of(record: Mapping[str, Any]) -> Way:
    return Way(
        client=str(record["client"]),
        here=record["provider"] == "",
        mfa_at_ms=record["mfa_at_ms"],
    )


_RESOLVE_LINK = ("idp", "resolve_link", "linked_principal")


def _fields(found: Mapping[str, Any] | None, like: Mapping[str, Any]) -> dict[str, Any]:
    return {name: (found or {}).get(name) for name in like}
