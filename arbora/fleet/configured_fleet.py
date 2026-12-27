"""The servers the deployment names, served without the engine (ARBORA-FLEET-R101.30).

``mcp_config.json`` is the authority for the servers it names: arbora reads it at the
start, writes none of it to the engine and serves each server as soon as its handshake
succeeds. The engine's records add what changed at run time: a server that somebody
registered, and a configured server that somebody disabled, removed or admitted. They
are read before the first contact; until then every configured server is switched off.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import logging
import re
from collections.abc import (
    Awaitable,
    Callable,
    Collection,
    Iterable,
    Iterator,
    Mapping,
)
from contextlib import contextmanager
from pathlib import Path
from types import MappingProxyType
from typing import Any

from arbora.core.transport import host_of
from arbora.fleet.admission import Facts
from arbora.fleet.entry_fields import (
    GIVEN_TO_A_CONNECTOR,
    connection_of,
    entry_fault,
)
from arbora.fleet.launch_gate import (
    FIRST_START_ACTOR,
    endpoint_approved,
    endpoint_digest,
)
from arbora.fleet.mcp_catalog import parse_mcp_servers
from arbora.fleet.operator_file import Writer, read_operator_file
from arbora.fleet.server_class import INSTRUCTIONS_KEY
from arbora.fleet.server_registry import (
    _NAME,
    EVENT_LABEL,
    HOLD_NEW_ENDPOINT,
    REGISTRATION_LABEL,
    DeclaredAuth,
    Desired,
    RegistryRefused,
    ServerRegistration,
    ServerRegistry,
    ServerRegistryView,
    _decode,
    _from_file_entry,
    registration_node,
    registry_view,
)
from arbora.unique_records import create_record, create_records

__all__ = [
    "ConfiguredRegistry",
    "ConfiguredView",
    "configured_file",
    "configured_registrations",
    "engine_decides",
    "is_configured",
    "learn_registration",
]

logger = logging.getLogger(__name__)

#: What the history says when arbora records the effects of a pack.
PACK_EFFECTS = "pack-effects"
#: How many former releases of a connector arbora still knows; a late answer is younger.
_REPLACED_KEPT = 16
#: What it says when arbora records which connection fields the fleet file names.
FILE_SETTINGS = "file-settings"
#: What it says when arbora records how the check of a release ended.
RELEASE_CHECK = "release-check"

#: Name endings that no public address has.
_INSIDE = (
    ".svc",
    ".cluster.local",
    ".local",
    ".localhost",
    ".internal",
    ".lan",
    ".home.arpa",
    ".arpa",
)


#: A host that is only a number is an address in another notation, never a name.
_NUMBER = re.compile(r"(?:0x[0-9a-f]*|[0-9]+)")


def _inside(url: str, private_hosts: Collection[str]) -> bool:
    """Whether the address is in the cluster or the own network, without a lookup."""
    host = host_of(url)
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        named = {item.lower() for item in private_hosts}
        return _bare_name(host) or host in named or host.endswith(_INSIDE)


def _bare_name(host: str) -> bool:
    return "." not in host and not _NUMBER.fullmatch(host)


def _kind(entry: Mapping[str, Any], private_hosts: Collection[str]) -> str:
    """What the entry says it is; else a connector, except at an outside address.

    Only a connector receives arbora's login. An address outside the own network gets
    it only when the entry says ``"kind": "connector"``.
    """
    said = str(entry.get("kind") or "")
    if said in ("connector", "external"):
        return said
    url = str(entry.get("url") or "")
    return "connector" if not url or _inside(url, private_hosts) else "external"


_NO_ENTRY = "the name or the form of the entry is not valid"
_NO_SERVER = "its address, command, login or keys can not be used"


def _fault_of(name: str, entry: Any, private_hosts: Collection[str]) -> str:
    """What the entry says that arbora can not take; empty when it reads well."""
    if not isinstance(entry, Mapping) or not _NAME.fullmatch(name):
        return _NO_ENTRY
    return entry_fault(entry, _kind(entry, private_hosts))


def _taken(
    name: str, entry: Any, private_hosts: Collection[str]
) -> ServerRegistration | None:
    if _fault_of(name, entry, private_hosts):
        return None
    return _from_file_entry(name, entry, frozenset())


def refused_entries(
    path: Path | None, private_hosts: Collection[str] = ()
) -> dict[str, str]:
    """Why each server that the fleet file names and arbora does not take is left out."""
    if path is None or not path.is_file():
        return {}
    entries = parse_mcp_servers(path.read_bytes()).items()
    return {
        str(name): _fault_of(str(name), entry, private_hosts) or _NO_SERVER
        for name, entry in entries
        if _taken(str(name), entry, private_hosts) is None
    }


def _registration(
    name: str, entry: Any, private_hosts: Collection[str]
) -> ServerRegistration | None:
    """One entry of the fleet file as a registration; ``None`` for an unusable one."""
    found = _taken(name, entry, private_hosts)
    if found is None:
        return None
    found = found.with_connection(connection_of(entry))
    package = entry.get("package")
    return found.model_copy(
        update={
            "kind": _kind(entry, private_hosts),
            "package": package if isinstance(package, str) else "",
        }
    )


def _log_kept_back(found: Mapping[str, ServerRegistration]) -> None:
    """Name what the file asked for and arbora does not do; never a value."""
    for name, item in found.items():
        if item.refused:
            logger.warning(
                "server %s: %s held a literal secret and was not taken; give it in the "
                "fleet file as a reference (env://NAME, vault://PATH or secret://NAME)",
                name,
                ", ".join(item.refused),
            )
    outside = sorted(name for name, item in found.items() if item.kind == "external")
    if outside:
        logger.info(
            "servers outside the own network are served without arbora's login: %s",
            ", ".join(outside),
        )


def configured_registrations(
    path: Path | None, private_hosts: Collection[str] = ()
) -> dict[str, ServerRegistration]:
    """The registration of each usable entry of the fleet file, by name."""
    return configured_file(path, private_hosts)[0]


def configured_file(
    path: Path | None, private_hosts: Collection[str] = ()
) -> tuple[dict[str, ServerRegistration], Writer]:
    """The registrations of the fleet file, and who can write it.

    A file that others can write also decides no login: each of its servers is then an
    outside one and gets no declared header (ARBORA-FLEET-R101.33).
    """
    if path is None or not path.is_file():
        return {}, Writer.OTHERS
    content, writer = read_operator_file(path)
    read = (
        _registration(str(name), entry, private_hosts)
        for name, entry in parse_mcp_servers(content).items()
    )
    found = {item.name: item for item in read if item is not None}
    if not writer:
        found = {name: _without_login(item) for name, item in found.items()}
    _log_kept_back(found)
    if found and not writer:
        logger.error(
            "others than the operator can write %s, so its commands do not start and its "
            "remote servers get no login",
            path,
        )
    return found, writer


def _without_login(item: ServerRegistration) -> ServerRegistration:
    if item.transport == "stdio":
        return item  # the check before its start refuses it, with the reason
    given = connection_of(item.child_config())
    kept = {name: given[name] for name in given.keys() - GIVEN_TO_A_CONNECTOR}
    outside = {
        "kind": "external",
        "auth": DeclaredAuth(),
        "listener_key_ref": "",
        "voucher_key_ref": "",
        "allowed_private_hosts": (),
    }
    return item.model_copy(update=outside).with_connection(kept)


async def _nothing(_name: str) -> None:
    """Nobody records the outcome of a check yet."""


def release_digest(evidence: str) -> str:
    """The digest under which the record of a connector names a release."""
    return hashlib.sha256(evidence.encode()).hexdigest()


class ConfiguredView(ServerRegistryView):
    """The registry view of a deployment: its fleet file under the engine's records."""

    def __init__(
        self,
        configured: Mapping[str, ServerRegistration],
        refused: Mapping[str, str] = MappingProxyType({}),
        *,
        writer: Writer = Writer.OTHERS,
    ) -> None:
        super().__init__()
        self.configured = dict(configured)
        #: Who can write the file; that decides what its entries may do.
        self.writer = writer
        #: The servers that the fleet file names in a way that arbora does not take, and
        #: why. None of them is served, also not as an earlier start recorded it.
        self.refused_entries = dict(refused)
        self._name_the_refused()
        #: Whether the engine's records were read; no server is contacted before.
        self.recorded = False
        self._proofs: dict[str, tuple[tuple[Any, ...], str]] = {}
        #: Changes with every proof, so that a kept catalog is known to be old.
        self.proof_mark: object = object()
        #: What the status says about the last check of each connector's release.
        self.proof_notes: dict[str, dict[str, Any]] = {}
        #: What a person set for each server, also while a failed proof keeps it out.
        self._set: dict[str, Desired] = {}
        #: Connectors whose proof failed, with their address and the reason.
        self._failed: dict[str, tuple[tuple[Any, ...], str]] = {}
        #: Takes a server out of the running catalog; bound by the start of the fleet.
        self.leave: Callable[[str], Awaitable[Any]] | None = None
        #: Writes how the last check of a connector's release ended into its record.
        self.record_proof: Callable[[str], Awaitable[None]] = _nothing
        #: The connectors where that is still to be written.
        self.proof_unwritten: frozenset[str] = frozenset()
        #: Makes the running catalog follow a switch that another process has set.
        self.follow: Callable[[str], None] = lambda _name: None
        #: Tries a server again that failed here; a person did so in another process. What
        #: it gives back ends when the new try has begun.
        self.try_again: Callable[[str], Awaitable[None] | None] = lambda _name: None
        #: Called with the connector whose proof is dropped, so that nobody is served an
        #: older catalog and its older list decides about no call.
        self.proof_dropped: Callable[[str], None] = lambda _name: None
        #: Has the pack of a connector read soon; bound with the onboarding.
        self.read_soon: Callable[[str], None] = lambda _name: None
        #: The evidence of the releases that each connector no longer serves, newest last.
        self.replaced: dict[str, tuple[str, ...]] = {}
        #: Counts, for each connector, what was learned about its release.
        self.release_seen: dict[str, int] = {}
        #: The replaced connectors whose present release carries no evidence.
        self.unsaid: set[str] = set()
        #: Asks a connector again which release it serves; bound with the multiplexer.
        self.ask_again: Callable[[str], Awaitable[Any]] | None = None
        #: The question that is under way for a connector; others wait for its answer.
        self.being_asked: dict[str, asyncio.Task[bool]] = {}
        #: The evidence in the last answer of each connector, proven or not.
        self.served: dict[str, str] = {}
        #: The effects in the pack of each connector that the engine holds or its record
        #: names. Only a proven release gets there.
        self.pack_effects: Mapping[str, Mapping[str, str]] = {}
        #: The connectors whose pack is through all its steps since this start, and the
        #: effects of the pack before for one that is being replaced.
        self.settled: set[str] = set()
        self.held_effects: dict[str, Mapping[str, str]] = {}
        #: The release evidence of the pack that came through last, for each connector.
        self.settled_release: dict[str, str] = {}
        #: The digest of that pack in the engine, and the connectors whose present pack a
        #: read of the engine catalog held.
        self.settled_pack: dict[str, str] = {}
        self.shown: set[str] = set()
        #: The servers that this start asks for their release first.
        self.release_first: Any = None
        #: The scopes that each of these packs asks of a caller, where they are known.
        self.pack_scopes: Mapping[str, frozenset[str]] = {}
        #: The connectors that are not served because of a damaged record, each with the
        #: reason, and every connector with any damaged record (ARBORA-FLEET-R051.3).
        self.damaged: Mapping[str, str] = {}
        self.damaged_packs: frozenset[str] = frozenset()
        #: When arbora last imported the pack of such a connector again.
        self.repair_tried: dict[str, str] = {}
        #: The effects each connector declared before its proof, by tool.
        self.live_effects: dict[str, dict[str, str]] = {}
        #: The connectors whose tool list arbora has read since the start, and since the
        #: engine holds their present pack.
        self.heard: set[str] = set()
        #: The connectors that did not answer the last question, and how the last import
        #: of a pack ended without it (ARBORA-FLEET-R101.56).
        self.silent: set[str] = set()
        self.stopped: dict[str, Any] = {}
        #: Whether arbora still has to finish a connector; bound with the onboarding.
        self.works_on: Callable[[str], bool] = lambda _name: False
        #: The tools of each unproven connector that run without a question.
        self.unasked: Mapping[str, frozenset[str]] = {}
        #: The proven connectors whose release the engine is still to record, each with
        #: the reason why the last try failed.
        self.unrecorded: dict[str, str] = {}
        #: The definitions an outside server had when this process first saw them.
        self.first_seen: dict[str, dict[str, str]] = {}
        super().replace(_switched_off(self.configured.values()))

    def replace(
        self,
        registrations: tuple[ServerRegistration, ...],
        unreadable: Collection[str] = (),
    ) -> None:
        """Take the engine's records; an unreadable one switches its server off."""
        kept = self._still_named(registrations)
        merged = self.configured | _by_name(map(self._merged, kept))
        merged |= _doubtful(merged, unreadable)
        super().replace(tuple(map(self._without_failed, merged.values())))
        self.recorded = True

    def take(
        self, name: str, stored: ServerRegistration | None, *, unreadable: bool = False
    ) -> None:
        """Follow the engine's record of one server, by the same rules as ``replace``."""
        item = self.configured.get(name) if stored is None else self._followed(stored)
        if item is not None and unreadable:
            [item] = _switched_off([item])
        super().take(name, None if item is None else self._without_failed(item))

    def _followed(self, stored: ServerRegistration) -> ServerRegistration | None:
        """What a record says here; ``None`` once the fleet file names its server no longer."""
        if self.configured and self.left_the_file(stored):
            self._note_gone(self.gone | {stored.name})
            return None
        self.gone -= {stored.name}
        return self._merged(stored)

    def _still_named(
        self, registrations: tuple[ServerRegistration, ...]
    ) -> tuple[ServerRegistration, ...]:
        """The records without those of servers that the fleet file names no longer.

        A file without any usable entry does not say that every server was removed: the
        recorded ones stay as they were, and the fault names the file.
        """
        gone = frozenset(r.name for r in registrations if self.left_the_file(r))
        if gone and not self.configured:
            self.faults.setdefault("fleet_file", "NO_USABLE_ENTRY")
            gone &= self.refused_entries.keys()
        self._note_gone(gone)
        return tuple(r for r in registrations if r.name not in gone)

    def _note_gone(self, gone: frozenset[str]) -> None:
        if gone - self.gone:
            logger.warning(
                "not served, removed from the configuration: %s",
                ", ".join(sorted(gone)),
            )
        self.gone = gone

    def left_the_file(self, stored: ServerRegistration) -> bool:
        """Whether the record is of the fleet file and its entry is not there now."""
        named = stored.name in self.configured
        return stored.configured and not named and stored.desired != "removed"

    def drop_unnamed(self, raw_catalog: dict[str, Any]) -> None:
        """Take every server out of the engine's catalog that no record or entry names.

        The engine keeps the pack of a connector whose entry was deleted; the pack alone
        gives it no right to be contacted (ARBORA-FLEET-R101.32).
        """
        from arbora.fleet.onboarding_capture import self_served_connectors

        named = {item.name for item in self.snapshot()} | set(self_served_connectors())
        for name in raw_catalog.keys() - named:
            del raw_catalog[name]

    def recorded_release(self, name: str) -> tuple[str, str]:
        """The release of the last pack and its digest, for the present address."""
        found = self.get(name)
        if found is None or not (found.pack_release and found.pack_digest):
            return "", ""
        return found.pack_release, found.pack_digest

    def is_pack_release(self, name: str, evidence: str) -> bool:
        """Whether the last pack of a connector is of the release with this evidence.

        Until a pack came through in this start, its record says so: a connector that
        proves the recorded release is served from its stored pack (R041.29).
        """
        settled = self.settled_release.get(name)
        if settled is None:
            return self.recorded_release(name)[0] == release_digest(evidence)
        return settled == evidence

    def shown_release(self, name: str) -> tuple[str, str] | None:
        """The proven release and its pack, once the pack is through and was read back."""
        evidence = self.proven_evidence(name)
        through = name in self.settled & self.shown
        if not (through and evidence and self.settled_release.get(name) == evidence):
            return None
        pack = self.settled_pack.get(name)
        return (release_digest(evidence), pack) if pack else None

    def proven_evidence(self, name: str) -> str:
        """The release evidence proven for this name at its present address."""
        endpoint, evidence = self._proofs.get(name, ((), ""))
        found = self.get(name)
        same = found is not None and found.endpoint_fields() == endpoint
        return evidence if same else ""

    def keep_proof(self, registration: ServerRegistration, evidence: str) -> None:
        self.served[registration.name] = evidence
        self.unsaid.discard(registration.name)
        self._count_release(
            registration.name,
            self.proven_evidence(registration.name) != evidence,
        )
        self._proofs[registration.name] = (registration.endpoint_fields(), evidence)
        self.replaced[registration.name] = self._replaced_but(
            registration.name, evidence
        )
        self.proof_mark = object()

    def _replaced_but(self, name: str, evidence: str) -> tuple[str, ...]:
        return tuple(e for e in self.replaced.get(name, ()) if e != evidence)

    def former_releases(self, name: str) -> frozenset[str]:
        """What an answer names that is of a release before; empty means none named."""
        before = self.replaced.get(name, ())
        silent = ("",) if before and name not in self.unsaid else ()
        return frozenset((*before, *silent))

    def note_replaced(self, name: str, evidence: str, now: str) -> None:
        """The connector was seen to serve ``now`` instead of ``evidence`` (R101.52).

        A connector that went back to a former release serves that one again.
        """
        self.unsaid.discard(name)
        older = (*self._replaced_but(name, evidence), evidence)
        kept = tuple(e for e in older if e != now)
        self.replaced[name] = kept[-_REPLACED_KEPT:]
        self._count_release(name)

    def _count_release(self, name: str, new: bool = True) -> None:
        self.release_seen[name] = self.release_seen.get(name, 0) + int(new)

    def drop_proof(self, name: str) -> None:
        """Forget the proof and all that the connector said under it (R101.52)."""
        self._proofs.pop(name, None)
        self.served.pop(name, None)
        self.stopped.pop(name, None)
        self.heard.discard(name)
        self.live_effects.pop(name, None)
        self.proof_mark = object()
        self.proof_dropped(name)

    def take_out(self, registration: ServerRegistration, reason: str) -> None:
        """Switch a connector off whose proof failed, until a person enables it."""
        self._failed[registration.name] = (registration.endpoint_fields(), reason)
        super().put(self._without_failed(registration))
        self.drop_proof(registration.name)

    def failed(self, name: str) -> str:
        """Why the proof of this connector failed at its present address, or empty."""
        found = self.get(name)
        return self._reason(found) if found is not None else ""

    def _reason(self, item: ServerRegistration) -> str:
        endpoint, reason = self._failed.get(item.name, ((), ""))
        return reason if item.endpoint_fields() == endpoint else ""

    def awaits_a_person(self, item: ServerRegistration) -> bool:
        """Whether an entry came into the file after the first start, unconfirmed.

        An agent under the person's own account can write the file as this person can, so a
        new or changed entry is not served before the person confirms it (R101.33).
        """
        alone = not getattr(self.settings, "serves_people", False)
        own = self.writer is Writer.OWN_ACCOUNT and item.name in self.configured
        return own and alone and not endpoint_approved(item)

    def _is_held(self, item: ServerRegistration) -> bool:
        return bool(self._reason(item)) or self.awaits_a_person(item)

    def _without_failed(self, item: ServerRegistration) -> ServerRegistration:
        self._set[item.name] = item.desired
        off = item.wanted and self._is_held(item)
        return item.model_copy(update={"desired": "disabled"}) if off else item

    def first_sight(
        self, name: str, unseen: Mapping[str, str] = MappingProxyType({})
    ) -> Mapping[str, str]:
        """What an outside server served first, now or at an earlier start."""
        return self.first_seen.get(name) or self.recorded_sight(name) or unseen

    def recorded_sight(self, name: str) -> dict[str, str]:
        """What an earlier start recorded without a person's approval."""
        found = self.get(name)
        return {} if found is None or found.approved_by else dict(found.approved)

    def note_first_sight(self, name: str, info: Mapping[str, Any]) -> None:
        """Keep the digests of the first answer of each list of an outside server.

        A list that failed is kept with its first answer. A server that lets one list
        fail for ever still has its other lists pinned.
        """
        found = self.get(name)
        if found is None or found.kind != "external" or info.get("error"):
            return
        known = self.first_sight(name)
        self.first_seen[name] = {**known, **_first_answers(info, known)}

    def put(self, registration: ServerRegistration) -> None:
        """Take what a person decided; that ends a failure and an old removal."""
        self._failed.pop(registration.name, None)
        self.gone -= {registration.name}
        self.proof_mark = object()
        super().put(self._merged(registration))

    def put_seen(self, registration: ServerRegistration) -> None:
        """Take what arbora itself recorded; a connector that is out stays out."""
        super().put(self._without_failed(self._merged(registration)))

    def learn(self, stored: ServerRegistration) -> bool:
        """Take the engine's record of one server; whether its switch has moved.

        Another process may have written it (ARBORA-FLEET-R101.42). A record that is not
        newer changes nothing.
        """
        before = self._by_name.get(stored.name)
        if stored.revision <= self.revision_of(stored.name) or self.left_the_file(
            stored
        ):
            return False
        if not stored.proof_failed and stored.name not in self.proof_unwritten:
            # This process wrote its failure; whoever wrote after it has ended that.
            self._failed.pop(stored.name, None)
        self.put_seen(stored)
        self.proof_mark = object()
        return before is None or self._by_name[stored.name].desired != before.desired

    def revision_of(self, name: str) -> int:
        found = self._by_name.get(name)
        return found.revision if found is not None else 0

    def _name_the_refused(self) -> None:
        for name, why in self.refused_entries.items():
            self.faults[f"fleet_file:{name}"] = why
            logger.error("the server %r of the fleet file is not served: %s", name, why)

    def said_by(self, stored: ServerRegistration) -> Facts:
        """What the engine's record of a connector says about its use."""
        return self._merged(stored).facts()

    def known(self, name: str) -> Facts:
        """What this process knows about a connector, its own last check included."""
        removed = self._set.get(name) == "removed"
        damaged = Facts(damaged=name in self.damaged, removed=removed)
        item = self.get(name)
        if item is None:
            return damaged
        said = item.model_copy(update={"desired": self._set.get(name, item.desired)})
        return Facts(release=self._reason(item)) | damaged | said.facts()

    def _merged(self, stored: ServerRegistration) -> ServerRegistration:
        """The file decides address and class; the record decides whether it is served.

        A server that a person admitted as external keeps that admission at its address.
        """
        named = self.configured.get(stored.name)
        if named is None:
            return stored
        desired = _desired(stored, named)
        if _admitted_outside(stored, named):
            admitted = stored.model_copy(update={"desired": desired})
            return admitted.connected_as(named)
        kept = {
            "desired": desired,
            "revision": stored.revision,
            # As recorded: the difference to the file is written down.
            "settings": stored.settings,
            # It names the digest of what a person approved, so it holds for that only.
            "endpoint_approved": stored.endpoint_approved,
            "endpoint_approved_by": stored.endpoint_approved_by,
        }
        kept |= _kept_readers(stored, named)
        return named.model_copy(update=kept | _kept_effects(stored, named))


#: Which list of a server brings each kind of definition; a kind without one always came.
_LIST_OF = MappingProxyType(
    {
        "prompt": "prompts",
        "resource": "resources",
        "skill": "resources",
        "resource_template": "resource_templates",
    }
)
_KINDS = ("tool", *_LIST_OF)


def _first_answers(info: Mapping[str, Any], known: Mapping[str, str]) -> dict[str, str]:
    """The digests of the lists that answered now for the first time.

    The entry ``<kind>:`` says that the list of this kind was seen, also an empty one.
    """
    failed = info.get("catalog_family_errors") or {}
    new = {
        f"{kind}:"
        for kind in _KINDS
        if _LIST_OF.get(kind) not in failed and f"{kind}:" not in known
    }
    digests = info.get("definition_digests") or {}
    taken = {
        key: digest
        for key, digest in digests.items()
        if f"{key.partition(':')[0]}:" in new or (key == INSTRUCTIONS_KEY and not known)
    }
    return dict.fromkeys(new, "seen") | taken


def _doubtful(
    merged: Mapping[str, ServerRegistration], unreadable: Collection[str]
) -> dict[str, ServerRegistration]:
    """The servers whose record is unreadable: a person may have switched them off."""
    return _by_name(
        _switched_off(merged[name] for name in unreadable if name in merged)
    )


def _kept_readers(
    stored: ServerRegistration, named: ServerRegistration
) -> dict[str, Any]:
    """Who may read its records, as somebody set it for this address (R101.72)."""
    if stored.endpoint_fields() != named.endpoint_fields():
        return {}
    return {"readers": stored.readers, "writers": stored.writers}


def _kept_effects(
    stored: ServerRegistration, named: ServerRegistration
) -> dict[str, Any]:
    """The effects and scopes of the last proven pack, and who decided the state."""
    if named.kind != "connector":
        return {}
    pack = stored.model_dump(include={"origin", "effects", "has_pack", "pack_scopes"})
    return pack | _confirmation(stored, named) | _kept_hold(stored, named)


def _kept_hold(stored: ServerRegistration, named: ServerRegistration) -> dict[str, Any]:
    """The hold on its own judgement, which a restart or a new address never ends (R867.6)."""
    moved = stored.endpoint_fields() != named.endpoint_fields()
    return {"by_call_hold": stored.by_call_hold or (HOLD_NEW_ENDPOINT if moved else "")}


def _confirmation(
    stored: ServerRegistration, named: ServerRegistration
) -> dict[str, Any]:
    """Who confirmed it and how its release was found, at this address only (R101.40)."""
    if stored.endpoint_fields() != named.endpoint_fields():
        return {}
    return stored.model_dump(
        include={
            "approved",
            "approved_by",
            "definitions",
            "readers",
            "writers",
            "system",
            "proof_failed",
            "pack_release",
            "pack_digest",
        }
    )


def _desired(stored: ServerRegistration, named: ServerRegistration) -> str:
    """The state a person set; a record that only copied the file says nothing."""
    return named.desired if stored.origin == "seed" else stored.desired


def _admitted_outside(stored: ServerRegistration, named: ServerRegistration) -> bool:
    kinds = {stored.kind, named.kind}
    return kinds == {"external"} and stored.endpoint_fields() == named.endpoint_fields()


def _lacks_pack(current: ServerRegistration, pack: Mapping[str, Any]) -> bool:
    """Whether the record of a connector still lacks what its pack says."""
    known = all(getattr(current, field) == value for field, value in pack.items())
    return current.kind == "connector" and not known


def _takes_first_sight(current: ServerRegistration, digests: Mapping[str, str]) -> bool:
    """Whether the record of an outside server still lacks what was seen first."""
    open_record = current.kind == "external" and not current.approved_by
    return open_record and dict(current.approved) != dict(digests)


def _by_name(
    registrations: Iterable[ServerRegistration],
) -> dict[str, ServerRegistration]:
    return {item.name: item for item in registrations}


def _switched_off(
    registrations: Iterable[ServerRegistration],
) -> tuple[ServerRegistration, ...]:
    return tuple(
        item.model_copy(update={"desired": "disabled"}) for item in registrations
    )


def _names_of(row: Mapping[str, Any]) -> list[str]:
    """Every name that an unreadable record gives; without one the whole read failed."""
    key = str(row.get("id") or "").removeprefix(registration_node(""))
    names = [name for name in (key, row.get("name")) if name]
    if not names:
        raise ValueError("a server record without a name is unreadable")
    return [str(name) for name in names]


#: How often one outcome is written against a record that others change meanwhile.
_WRITE_TRIES = 5


#: Says that this store has seen a fleet file; entries that come later need a person.
FIRST_START = "mcp:fleet-file:first-start"
FIRST_START_LABEL = "FleetFileFirstStart"


class ConfiguredRegistry(ServerRegistry):
    """The registry of record; a configured server gets a record with its first change."""

    _view: ConfiguredView

    def load(self) -> tuple[ServerRegistration, ...]:
        """Read every record with one query and refresh the view."""
        self._read_protection()
        found: list[ServerRegistration] = []
        unreadable: list[str] = []
        for row in self._rows():
            try:
                found.append(_decode(row["body"]))
            except (KeyError, TypeError, ValueError):
                unreadable.extend(_names_of(row))
        if unreadable:
            logger.error(
                "switched off, their records are unreadable: %s", ", ".join(unreadable)
            )
        self._view.replace(tuple(found), unreadable)
        self._take_the_first_start()
        return self._view.snapshot()

    def _take_the_first_start(self) -> None:
        """Confirm what the fleet file names at the very first start, and name the rest.

        The mark is written before the confirmations: a start that ends in between leaves
        entries that wait for a person, and none that starts unseen.
        """
        waiting = [
            item
            for name in self._view.configured
            if (item := self._view.get(name)) and self._view.awaits_a_person(item)
        ]
        if self._is_the_first_start():
            waiting = [item for item in waiting if not self._confirmed_now(item)]
        if waiting:
            logger.warning(
                "not served, new or changed in the fleet file and not confirmed: %s",
                ", ".join(sorted(item.name for item in waiting)),
            )

    def _is_the_first_start(self) -> bool:
        try:
            return bool(self._engine.create_node(FIRST_START, FIRST_START_LABEL, {}))
        except Exception:  # an entry without its confirmation is not served
            logger.warning("the first start is not recorded", exc_info=True)
            return False

    def _confirmed_now(self, item: ServerRegistration) -> bool:
        """One entry that can not be recorded holds up no other one."""
        try:
            digest = endpoint_digest(item)
            self.approve_endpoint(item.name, digest, actor=FIRST_START_ACTOR)
        except Exception:
            logger.warning("%s is not confirmed", item.name, exc_info=True)
            return False
        return True

    def get(self, name: str) -> ServerRegistration | None:
        """The registration as the engine records it now; an unreadable record is off."""
        try:
            return super().get(name)
        except ValueError:
            logger.error("switched off, its record is unreadable: %s", name)
        self._view.take(name, None, unreadable=True)
        return self._view.get(name)

    def register(
        self, registration: ServerRegistration, *, actor: str
    ) -> ServerRegistration:
        """Add a server; a configured name keeps the address of its file entry."""
        self._refuse_configured(registration.name, "bring it back with enable")
        return super().register(registration, actor=actor)

    def _refuse_configured(self, name: str, hint: str) -> None:
        if name in self._view.configured:
            raise RegistryRefused("SERVER_CONFIGURED", hint)

    def _require(self, name: str) -> ServerRegistration:
        """The present registration; a removed configured server can be enabled again."""
        found = self._record(name) if name in self._view.configured else None
        return found if found is not None else super()._require(name)

    def remember_first_sight(self) -> None:
        """Record what each outside server served first; a later change is held.

        Nobody approved it: its effects still ask, and the record names no approver.
        """
        for name, digests in dict(self._view.first_seen).items():
            current = self._view.get(name)
            if current is not None and _takes_first_sight(current, digests):
                self._remember(current, "first-sight", approved=digests)

    def remember_settings(self) -> None:
        """Record which connection fields the fleet file names for each recorded server."""
        for name, named in self._view.configured.items():
            current = self._view.get(name)
            if current is not None and current.settings != named.settings:
                self._remember(current, FILE_SETTINGS, settings=named.settings)

    def remember_packs(self) -> None:
        """Record the effects and the scopes of each proven connector's pack.

        A start reads the records before it contacts a server, and the engine catalog
        much later. A stricter effect and a scope of the pack count from the first call.
        The first records of a fleet are written together (ARBORA-FLEET-R101.39).
        """
        for current, pack in self._first_records(list(self._lacking())):
            self._remember(current, PACK_EFFECTS, **pack)

    def unwritten(self) -> frozenset[str]:
        """The connectors whose last outcome the engine has not taken yet."""
        return self._view.proof_unwritten

    def remember_proofs(self) -> None:
        """Try again to write the outcomes that the engine did not take."""
        for name in sorted(self._view.proof_unwritten):
            self.remember_proof(name)

    def remember_proof(self, name: str) -> None:
        """Record how the last check of a release ended (ARBORA-FLEET-R101.42)."""
        self._view.proof_unwritten |= {name}
        try:
            self._write_or_reread(name)
        except Exception:  # it is tried again after a minute
            logger.warning("%s: the check is not recorded", name, exc_info=True)
            return
        self._view.proof_unwritten -= {name}

    def _write_or_reread(self, name: str) -> None:
        """Write the outcome; start anew at once when somebody else wrote meanwhile."""
        for _ in range(_WRITE_TRIES - 1):
            current = self._record(name)
            try:
                return self._write_proof(name, current)
            except Exception:
                now = self._record(name)
                if now is None or current is None or now.revision == current.revision:
                    raise
        return self._write_proof(name, self._record(name))

    def _write_proof(self, name: str, current: ServerRegistration | None) -> None:
        reason = self._view.failed(name)
        ended = bool(reason or self._view.proven_evidence(name))
        if current is None or not ended or current.proof_failed == reason:
            return
        update = {"proof_failed": reason, "revision": current.revision + 1}
        seen = current.model_copy(update=update)
        self._swap(current, seen, RELEASE_CHECK)
        self._view.put_seen(seen)
        self._event(RELEASE_CHECK, seen, RELEASE_CHECK)

    def _lacking(self) -> Iterator[tuple[ServerRegistration, dict[str, Any]]]:
        """The proven connectors whose record lacks what their pack says."""
        for current, pack in self._recorded_packs():
            said = pack | self._release_of(current, pack)
            if _lacks_pack(current, said):
                yield current, said

    def _recorded_packs(self) -> Iterator[tuple[ServerRegistration, dict[str, Any]]]:
        """The proven packs with their present record, once it may be written."""
        for name, pack in self._proven_packs().items():
            current = self._view.get(name)
            if current is not None and not self._comes_later(current):
                yield current, pack

    def _comes_later(self, current: ServerRegistration) -> bool:
        """Whether the first record of a pack waits until the pack is through.

        It then names the release too, with one write. A start that ends before finds no
        record, and every tool asks (ARBORA-FLEET-R101.37).
        """
        on_its_way = current.name in self._view.held_effects
        return on_its_way and not current.has_pack

    def _release_of(
        self, current: ServerRegistration, pack: Mapping[str, Any]
    ) -> dict[str, str]:
        """The release for the record; none beside effects that came from another pack."""
        known = self._view.shown_release(current.name)
        if known is None and not _lacks_pack(current, pack):
            return {}
        release, digest = known or ("", "")
        return {"pack_release": release, "pack_digest": digest}

    def _proven_packs(self) -> dict[str, dict[str, Any]]:
        """What a record keeps of each pack; never the effects without the scopes.

        A read that met a damaged record of a pack says nothing about that pack.
        """
        effects, scopes = self._view.pack_effects, self._view.pack_scopes
        whole = effects.keys() - self._view.damaged_packs
        return {
            name: {
                "effects": dict(effects[name]),
                "has_pack": True,
                "pack_scopes": tuple(sorted(scopes[name])),
            }
            for name in whole & scopes.keys()
            if self._view.proven_evidence(name)
        }

    def _first_records(
        self, due: list[tuple[ServerRegistration, dict[str, Any]]]
    ) -> list[tuple[ServerRegistration, dict[str, Any]]]:
        """Create the records that the engine lacks; return what is left to change."""
        first = [
            current.model_copy(update={**pack, "revision": current.revision + 1})
            for current, pack in due
        ]
        rows = [
            (registration_node(s.name), self._props(s, PACK_EFFECTS)) for s in first
        ]
        try:
            created = create_records(self._engine, REGISTRATION_LABEL, rows)
        except Exception:  # then each record is written on its own
            logger.warning("the first records are not written together", exc_info=True)
            return due
        new = [seen for seen, done in zip(first, created, strict=True) if done]
        for seen in new:
            self._view.put_seen(seen)
        self._events(PACK_EFFECTS, new, PACK_EFFECTS)
        return [item for item, done in zip(due, created, strict=True) if not done]

    def _events(
        self, action: str, registrations: list[ServerRegistration], actor: str
    ) -> None:
        rows = [self._event_row(action, seen, actor) for seen in registrations]
        try:
            create_records(self._engine, EVENT_LABEL, rows)
        except Exception:  # the records themselves are written
            logger.warning("%s has no history entries", action, exc_info=True)

    def _remember(
        self, current: ServerRegistration, action: str, **update: Any
    ) -> None:
        """Write what arbora itself saw; the record keeps its state and its origin."""
        update["revision"] = current.revision + 1
        self._write_seen(current, current.model_copy(update=update), action)

    def _write_seen(
        self, current: ServerRegistration, seen: ServerRegistration, action: str
    ) -> None:
        """Write one record; a failure keeps no other from its own, and is retried."""
        try:
            self._swap(current, seen, action)
            self._view.put_seen(seen)  # stored, so the next write starts from it
            self._event(action, seen, action)
        except Exception:  # each record on its own
            logger.warning(
                "%s: %s is not recorded", current.name, action, exc_info=True
            )

    def _props(self, registration: ServerRegistration, actor: str) -> dict[str, Any]:
        """The record; it says when the fleet file names the server."""
        if registration.name in self._view.configured:
            registration = registration.model_copy(update={"configured": True})
        return super()._props(registration, actor)

    def _record(self, name: str) -> ServerRegistration | None:
        stored = super()._record(name)
        if stored is None:
            return self._view.configured.get(name)
        return self._present(stored)

    def _present(self, stored: ServerRegistration) -> ServerRegistration:
        """The record as it counts now; without its entry it gives no rights."""
        if stored.name in self._view.gone:  # its name is free for a person
            return stored.model_copy(update={"desired": "removed"})
        return self._view._merged(stored)

    def set_desired(
        self, name: str, desired: Desired, *, actor: str
    ) -> ServerRegistration:
        """Record a person's decision; ``remove`` also ends the note of an old entry."""
        with self._note_ends(name, desired):
            return super().set_desired(name, desired, actor=actor)

    @contextmanager
    def _note_ends(self, name: str, desired: Desired) -> Iterator[None]:
        """End the note of a server that left the file, unless its record can not be written."""
        ends = self._view.gone & {"removed": {name}}.get(desired, set())
        self._view.gone -= ends
        try:
            yield
        except Exception:
            self._view.gone |= ends
            raise

    def update(
        self, name: str, changes: Mapping[str, Any], *, actor: str
    ) -> ServerRegistration:
        """Change a server of the registry; a configured one is changed in its file."""
        self._refuse_configured(name, "change it in mcp_config.json")
        return super().update(name, changes, actor=actor)

    def _swap(
        self, old: ServerRegistration, new: ServerRegistration, actor: str
    ) -> None:
        if super()._record(new.name) is not None:
            super()._swap(old, new, actor)
        elif not create_record(
            self._engine,
            registration_node(new.name),
            REGISTRATION_LABEL,
            self._props(new, actor),
        ):
            raise RegistryRefused("REGISTRATION_CONFLICT", new.name)


def unchanged_entries(
    current: dict[str, dict[str, Any]] | None,
    installed: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """The present entries that a new catalog holds with the same content."""
    present = (current or {}).items()
    return {name: config for name, config in present if installed.get(name) == config}


def note_first_sight(name: str, info: Mapping[str, Any]) -> None:
    """Keep what an outside server of the fleet file served first (R101.28)."""
    view = registry_view()
    if isinstance(view, ConfiguredView):
        view.note_first_sight(name, info)


def _follow(view: ConfiguredView, stored: ServerRegistration) -> None:
    """Take a newer record over, and do here what a person did in another process."""
    newer = stored.revision > view.revision_of(stored.name)
    if view.learn(stored):
        view.follow(stored.name)
    elif newer and stored.origin == "operator":
        view.try_again(stored.name)


def learn_registration(server: str, text: str) -> Facts:
    """Take the engine's record of a connector; what it says about its use (R101.42)."""
    view = registry_view()
    if not isinstance(view, ConfiguredView):
        return Facts()
    try:
        stored = _decode(text)
    except ValueError:
        return Facts(unreadable=True)
    _follow(view, stored)
    return Facts() if view.left_the_file(stored) else view.said_by(stored)


def is_configured(name: Any) -> bool:
    """Whether the deployment's fleet file names this server."""
    view = registry_view()
    return isinstance(view, ConfiguredView) and name in view.configured


def engine_decides(registration: Any, raw_catalog: Mapping[str, Any]) -> bool:
    """Whether the engine's pack, not the registration, says how a server is reached."""
    name, connector = registration.name, registration.kind == "connector"
    return connector and name in raw_catalog and not is_configured(name)
