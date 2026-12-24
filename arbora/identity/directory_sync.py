"""Scheduled directory sync apply (ARBORA-IDENTITY-R010.2.3.2).

The job ``identity.directory_sync`` runs every ``identity.ldap.sync_interval_seconds``
(default 900, range [60, 86400]). One run binds the directory, plans from the snapshot with
:func:`~arbora.identity.ldap.plan_directory_sync` and applies update, then deprovision
through the identity port. An account is made by its person's first sign-in and never here:
the engine would give the person a second one. A directory that does not answer skips the run and
keeps the prior state; a plan that takes something from more people than
``identity.ldap.max_deprovision_fraction`` (default 0.2, range [0, 1]) refuses before any
write. The plan carries each mapped user's full intended role set. A known user in no mapped
group loses the roles that the mapping gives, and keeps every other one. Nobody takes the
last administrator away. Arbora keeps no account store.

An account and an entry of the directory meet by the user name. The name of an account from
a sign-in is what the provider's token said, so the sync leaves such an account alone until
the operator states that the provider names people as the directory does
(``ARBORA_LDAP_SAME_NAMES_AS_PROVIDER``, ARBORA-IDENTITY-R010.2.3.5).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import asdict, dataclass
from typing import Any, Protocol

from arbora.identity.engine import IdentityUnavailable
from arbora.identity.engine_admin import IdentityRefused
from arbora.identity.ldap import (
    DirectoryUser,
    LdapBindConfig,
    SyncPlan,
    bind_directory,
    plan_directory_sync,
)

__all__ = [
    "JOB_ID",
    "SyncConfig",
    "SyncRefused",
    "SyncReport",
    "directory_sync_config",
    "run_sync",
]

logger = logging.getLogger(__name__)

JOB_ID = "identity.directory_sync"
_ADMIN_SCOPE = "identity:admin"
#: The engine gives this role to everybody it registers; the directory never takes it away,
#: because a lost role ends the person's sessions.
_EVERYBODY = "user"
#: Why an account stays as it is; the log names the setting that changes this.
_NAME_OF_THE_PROVIDER = (
    "the provider gave this name; see ARBORA_LDAP_SAME_NAMES_AS_PROVIDER"
)
INTERVAL_RANGE = (60, 86_400)
FRACTION_RANGE = (0.0, 1.0)
_PAGE = 500
#: Names that one line of the log holds at most; the report has the number.
_MOST_NAMED = 50


class SyncRefused(Exception):
    """A stable code; nothing was written."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Directory(Protocol):
    def bind(self, config: LdapBindConfig) -> None: ...

    def snapshot(self) -> Collection[DirectoryUser]: ...


@dataclass(frozen=True, slots=True)
class SyncConfig:
    bind: LdapBindConfig
    mapping: Mapping[str, Collection[str]]
    interval_seconds: int = 900
    max_deprovision_fraction: float = 0.2
    #: The provider's user names are the directory's, and nobody can change their own.
    same_names: bool = False

    def __post_init__(self) -> None:
        low, high = INTERVAL_RANGE
        if (
            type(self.interval_seconds) is not int
            or not low <= self.interval_seconds <= high
        ):
            raise ValueError("identity.ldap.sync_interval_seconds is out of range")
        if not FRACTION_RANGE[0] <= self.max_deprovision_fraction <= FRACTION_RANGE[1]:
            raise ValueError("identity.ldap.max_deprovision_fraction is out of range")


@dataclass(frozen=True, slots=True)
class SyncReport:
    updated: int
    deprovisioned: int
    #: People in a mapped group who have not signed in to arbora yet.
    waiting: int = 0
    #: People in no mapped group who lost the roles that the mapping gives.
    withdrawn: int = 0
    #: People whom the engine or the rule of the last administrator left as they were.
    refused: int = 0
    #: Accounts of the directory that it does not name any more; they stay as they are.
    missing: int = 0


def directory_sync_config(
    document: Mapping[str, Any],
    bind: LdapBindConfig,
    mapping: Mapping[str, Collection[str]],
) -> SyncConfig:
    block = (document.get("identity") or {}).get("ldap") or {}
    return SyncConfig(
        bind=bind,
        mapping=mapping,
        interval_seconds=int(block.get("sync_interval_seconds", 900)),
        max_deprovision_fraction=float(block.get("max_deprovision_fraction", 0.2)),
        same_names=block.get("same_names") is True,
    )


async def _existing(
    port: Any, client: Any, claims: Mapping[str, Any]
) -> dict[str, Any]:
    rows: dict[str, Any] = {}
    after = None
    while True:
        page = await port.identity(
            client,
            claims,
            "user",
            "list",
            {"after": after, "limit": _PAGE},
            expect="users",
        )
        rows.update({row["username"]: row for row in page})
        if len(page) < _PAGE:
            return rows
        after = page[-1]["principal_id"]


def _is_no_emergency_account(account: Mapping[str, Any]) -> None:
    """That account is nobody of the directory, whatever the entries there say."""
    if account.get("is_bootstrap"):
        raise IdentityRefused("EMERGENCY_ACCOUNT")


class _Changes:
    """The changes of one run, one person after another.

    A refusal for one person leaves that person as they were and does not stop the rest.
    """

    def __init__(
        self,
        port: Any,
        client: Any,
        claims: Mapping[str, Any],
        known: Mapping[str, Any],
        same_names: bool,
    ) -> None:
        self._port, self._client, self._claims = port, client, claims
        self.known, self._same_names = known, same_names
        #: The roles that administer arbora, once somebody may lose one.
        self._administering: frozenset[str] | None = None

    async def _send(
        self, family: str, op: str, request: dict[str, Any] | None, expect: str = "done"
    ) -> Any:
        return await self._port.identity(
            self._client, self._claims, family, op, request, expect=expect
        )

    async def each(self, change: Callable[[str], Any], names: Iterable[str]) -> int:
        """Apply ``change`` to each person; the number of those it was refused for."""
        refused = 0
        for name in names:
            try:
                _is_no_emergency_account(self.known[name])
                self._is_the_same_person(name)
                await change(name)
            except IdentityRefused as error:
                refused += 1
                logger.warning(
                    "the directory sync left %r as they were (%s)", name, error.code
                )
        return refused

    def missing(self, plan: SyncPlan) -> tuple[str, ...]:
        """The accounts that the directory does not name any more; the log names them."""
        names = _missing(self.known, plan, self._same_names)
        if names:
            logger.warning(
                "the directory does not name %d people any more, and they stay active: %s. "
                "Disable each one who left (arbora-identity disable --person <name>)",
                len(names),
                ", ".join(names[:_MOST_NAMED]),
            )
        return names

    def _is_the_same_person(self, name: str) -> None:
        """Refuse an account whose name somebody may have chosen at the provider."""
        source = str(self.known[name].get("source") or "")
        if not (self._same_names or source == "local" or source.startswith("ldap:")):
            raise IdentityRefused(_NAME_OF_THE_PROVIDER)

    async def _administering_roles(self) -> frozenset[str]:
        if self._administering is None:
            rows = await self._send("access", "list_roles", None, "roles")
            self._administering = frozenset(
                row["role_id"] for row in rows if _ADMIN_SCOPE in row.get("scopes", ())
            )
        return self._administering

    async def _keep_an_administrator(self, name: str, take: Collection[str]) -> None:
        """Refuse to take the right from ``name`` when nobody else administers arbora.

        Somebody else counts with every role they reach now, also with one that the
        sign-in provider or a group gives.
        """
        administering = await self._administering_roles()
        if administering.isdisjoint(take):
            return
        for other, row in self.known.items():
            person = row.get("kind") == "human" and row.get("status") == "active"
            if other == name or not person or row.get("is_bootstrap"):
                continue
            if administering & await self._port.reached(row["principal_id"]):
                return
        raise IdentityRefused("LAST_ADMIN_PROTECTED")

    async def _change(self, name: str, role: str, change: str) -> None:
        request = {"principal_id": self.known[name]["principal_id"], "role_id": role}
        await self._send("access", "change_user_role", {**request, "change": change})

    async def give_and_take(
        self, name: str, give: Collection[str], take: Collection[str]
    ) -> None:
        for role in sorted(give):
            await self._change(name, role, "add")
        if take:
            await self._keep_an_administrator(name, take)
        for role in sorted(take):
            await self._change(name, role, "remove")

    async def disable(self, name: str) -> None:
        principal_id = self.known[name]["principal_id"]
        status = {"principal_id": principal_id, "status": "disabled"}
        await self._send("user", "set_status", status)
        await self._send("session", "revoke_all", {"id": principal_id})


def _roles_of(known: Mapping[str, Any], name: str) -> set[str]:
    return set(known[name].get("roles", ()))


def _differences(
    known: Mapping[str, Any], wanted: Mapping[str, Collection[str]]
) -> dict[str, tuple[set[str], set[str]]]:
    """What each known person of the directory gets and loses, where it is anything."""
    found = {}
    for name in sorted(set(wanted) & set(known)):
        held, meant = _roles_of(known, name), set(wanted[name])
        give, take = meant - held, held - meant - {_EVERYBODY}
        if give or take:
            found[name] = (give, take)
    return found


def _missing(
    known: Mapping[str, Any], plan: SyncPlan, same_names: bool
) -> tuple[str, ...]:
    """Active people of the directory whom it does not name any more.

    An entry can be gone because the person left, or because a filter or a right of the
    reading account changed. So the operator is told, and nobody is locked out.
    """
    named = {*plan.assignments, *plan.deprovision, *plan.unmapped}
    return tuple(
        name
        for name, row in sorted(known.items())
        if name not in named and _of_directory(row, same_names)
    )


def _of_directory(row: Mapping[str, Any], same_names: bool) -> bool:
    """Whether the account is an active person's and follows the directory."""
    source = str(row.get("source") or "")
    follows = source.startswith("ldap:") or (same_names and source != "local")
    person = row.get("kind") == "human" and not row.get("is_bootstrap")
    return follows and person and row.get("status") == "active"


def _losers(
    plan: SyncPlan, known: Mapping[str, Any], mapping: Mapping[str, Collection[str]]
) -> dict[str, set[str]]:
    """What the directory gave to people who are in no mapped group any more."""
    gives = {role for roles in mapping.values() for role in roles}
    held = {n: _roles_of(known, n) & gives for n in plan.unmapped if n in known}
    return {name: roles for name, roles in sorted(held.items()) if roles}


def _read_directory(directory: Directory) -> Collection[DirectoryUser]:
    """The entries, or ``IdentityUnavailable``: half an answer takes nothing away."""
    try:
        return directory.snapshot()
    except IdentityUnavailable:
        raise
    except Exception as error:
        logger.warning("the directory could not be read (%s)", type(error).__name__)
        raise IdentityUnavailable("the directory could not be read") from error


async def run_sync(
    port: Any,
    client: Any,
    claims: Mapping[str, Any],
    directory: Directory,
    config: SyncConfig,
    *,
    emit: Callable[[Mapping[str, str]], None] = lambda event: None,
) -> SyncReport:
    """One sync run: bind, plan, then update, withdraw and deprovision."""

    def refuse(code: str) -> SyncRefused:
        emit({"op": JOB_ID, "outcome": code})
        return SyncRefused(code)

    try:
        bind_directory(directory, config.bind)
    except IdentityUnavailable:
        raise refuse("DIRECTORY_BIND_FAILED") from None
    try:
        snapshot = _read_directory(directory)
        plan = plan_directory_sync(snapshot, config.mapping)
    except IdentityUnavailable:
        raise refuse("DIRECTORY_READ_FAILED") from None

    most, everybody = config.max_deprovision_fraction, len(snapshot)
    if len(plan.deprovision) / everybody > most:
        raise refuse("DEPROVISION_FRACTION_EXCEEDED")
    known = await _existing(port, client, claims)
    losers = _losers(plan, known, config.mapping)
    if code := _too_much(plan, losers, everybody, most):
        raise refuse(code)
    return await _apply(
        _Changes(port, client, claims, known, config.same_names), plan, losers, emit
    )


def _too_much(
    plan: SyncPlan, losers: Collection[str], everybody: int, most: float
) -> str:
    """Why this answer of the directory takes nothing away; empty when it may."""
    if losers and not plan.assignments:
        # A directory that hides its groups looks as if everybody had left them.
        return "DIRECTORY_NAMES_NO_GROUP"
    if (len(plan.deprovision) + len(losers)) / everybody > most:
        return "DEPROVISION_FRACTION_EXCEEDED"
    return ""


async def _apply(
    changes: _Changes,
    plan: SyncPlan,
    losers: Mapping[str, set[str]],
    emit: Callable[[Mapping[str, str]], None],
) -> SyncReport:
    known, missing = changes.known, changes.missing(plan)
    wanted = plan.assignments
    change = _differences(known, wanted)
    gone = [name for name in plan.deprovision if name in known]

    async def update(name: str) -> None:
        await changes.give_and_take(name, *change[name])

    left = (
        await changes.each(update, change),
        await changes.each(
            lambda name: changes.give_and_take(name, (), losers[name]), losers
        ),
        await changes.each(changes.disable, gone),
    )
    report = SyncReport(
        updated=len(change) - left[0],
        withdrawn=len(losers) - left[1],
        deprovisioned=len(gone) - left[2],
        waiting=len(set(wanted) - set(known)),
        refused=sum(left),
        missing=len(missing),
    )
    counts = {name: str(count) for name, count in asdict(report).items()}
    emit({"op": JOB_ID, "outcome": "incomplete" if report.refused else "ok", **counts})
    return report
