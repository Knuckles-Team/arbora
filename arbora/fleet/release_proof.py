"""Prove the release of a served connector without holding it up (ARBORA-FLEET-R101.27).

The handshake reads the release evidence next to the tool list. The evidence is checked
against the recorded release after the connector is served. Until that succeeds the
connector carries a mark. "Proven" means that the connector names a known release; it does
not mean that arbora has verified the code that runs. Its tools run with the effect they declare, never a lower one
than the last proven pack had, and nothing else that it says about itself counts. A
release that does not fit takes the connector out. A proof is held for one name, one address and one evidence; any
other value of the three is unproven again.
"""

from __future__ import annotations

import logging
import time
from asyncio import create_task, get_running_loop, shield
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from types import MappingProxyType, SimpleNamespace
from typing import Any

from scion_sdk.manifest.release_digest import ReleaseDigestError, read_release_evidence
from scion_sdk.runner.errors import ReleaseVerificationError

from arbora.fleet.admission import Facts, admission
from arbora.fleet.catalog_items import CatalogItem
from arbora.fleet.configured_fleet import ConfiguredView, is_configured
from arbora.fleet.evidence_first import UNPROVEN_STATES, ReleaseState, release_state
from arbora.fleet.reachable_address import refused_address
from arbora.fleet.release_gate import RELEASE_URI, ReleaseGate, release_view
from arbora.fleet.server_class import ServerClass, held_items, policy_for
from arbora.fleet.server_registry import (
    ServerRegistration,
    record_refusal,
    registry_faults,
    registry_view,
)
from arbora.observability.boot_phases import process_age_s
from arbora.observability.gateway_metrics import publish_fleet_faults

__all__ = [
    "taken_out",
    "note_repair",
    "EFFECT_ORDER",
    "EVIDENCE",
    "PackEffects",
    "PackScopes",
    "asked_scopes",
    "may_know",
    "asks_no_more",
    "asks_until_proven",
    "as_declared_to",
    "awaits_confirmation",
    "changed_tools",
    "confirmed_effects",
    "declared_effects",
    "drop_changed_proof",
    "served_release",
    "waits_for_its_pack",
    "drop_replaced_proof",
    "failed_proof",
    "forget_answer",
    "is_proven",
    "is_late",
    "is_replaced",
    "release_name",
    "release_seen",
    "is_unread",
    "keep_proof",
    "known_effect",
    "note_catalog",
    "note_check",
    "learned_by_asking",
    "note_live_effects",
    "known_facts",
    "pack_effects",
    "prove",
    "proven_evidence",
    "proven_report",
    "read_evidence",
    "record_proven",
    "recorded_effects",
    "recorded_scopes",
    "release_proofs",
    "fleet_faults",
    "release_fields",
    "stated_effects",
    "states_more",
    "release_refused",
    "unproven",
    "with_known_effect",
]

logger = logging.getLogger(__name__)

#: The key of a probe that holds the release evidence the server gave with it.
EVIDENCE = "release_evidence"
#: The mark of a probe whose lists are not kept, because each person gets their own.
PER_PERSON = "per_person"
#: The mark of a probe that asked for the release only (ARBORA-FLEET-R101.30.2).
RELEASE_ONLY = "release_only"
#: The fields of a listed definition in which a server describes itself.
_CLAIMS = frozenset({"_meta", "meta"})
#: What a tool may say about its effect before the proof, in both spellings.
_EFFECT_HINTS = (
    "readOnlyHint",
    "read_only_hint",
    "destructiveHint",
    "destructive_hint",
    "idempotentHint",
    "idempotent_hint",
)
#: The effects from the mildest to the strictest, and those that ask a person.
EFFECT_ORDER = ("read", "write", "destructive", "admin")
_ASKS = frozenset({"destructive", "admin"})
#: The proof is there and does not fit; every other refusal is "not proven yet".
_FAILED = frozenset(
    {"RELEASE_DIGEST_MISMATCH", "RELEASE_EVIDENCE_INVALID", "SERVER_CLASS_CONFLICT"}
)
#: The mark of an item, and the state of a connector that was proven before.
UNPROVEN = "unproven"
#: The mark of a tool whose connector has not told its list since the start.
UNREAD = "unread"
_LOST = "was_proven"
#: What the status says about a proven server that showed its release first.
_COMPARED = frozenset(
    {
        ReleaseState.NOT_COMPARED,
        ReleaseState.COMPARING,
        ReleaseState.EQUAL,
        ReleaseState.DIFFERENT,
        ReleaseState.UNREACHABLE,
    }
)


class _Kept:
    """The release evidence read with the handshake, as the view the gate reads."""

    def __init__(self, evidence: str) -> None:
        self._evidence = evidence

    async def list_resources(self) -> list[Any]:
        return [SimpleNamespace(uri=RELEASE_URI)] if self._evidence else []

    async def read_resource(self, _uri: str) -> str:
        return self._evidence


class EvidenceUnread(ConnectionError):
    """A connector whose release is known did not say which one it serves now."""

    code = "RELEASE_UNREAD"


#: How a server says that it has no such resource, or no resources at all.
_NO_RESOURCE = frozenset({-32002, -32601, -32602})


def _says_there_is_none(failed: Exception) -> bool:
    """Whether the server answered; any other failure says nothing about its release."""
    from mcp.shared.exceptions import MCPError

    answered = isinstance(failed, MCPError) and failed.code in _NO_RESOURCE
    return answered or isinstance(failed, ReleaseDigestError)


async def _evidence_or_fault(server: str, session: Any) -> tuple[str, Exception | None]:
    """The evidence, empty when the server says that it has none, or why it was not read."""
    try:
        return await release_view(session).read_resource(RELEASE_URI), None
    except Exception as failed:
        logger.debug("%s showed no release evidence", server, exc_info=True)
        return "", None if _says_there_is_none(failed) else failed


async def read_evidence(server: str, session: Any) -> str:
    """The release evidence a connector serves; empty when it serves none.

    The resource is optional. A fault is no answer, so it is asked once more.

    Raises:
        EvidenceUnread: twice a fault, and arbora knows a release of this connector. The
            proof stays, and this connection is not used.
    """
    if policy_for(server).server_class is not ServerClass.CONNECTOR:
        return ""
    evidence, fault = await _evidence_or_fault(server, session)
    return evidence if fault is None else await _evidence_after_a_fault(server, session)


async def _evidence_after_a_fault(server: str, session: Any) -> str:
    evidence, fault = await _evidence_or_fault(server, session)
    if fault is not None and served_release(server):
        raise EvidenceUnread(f"{server} did not show its release") from fault
    return evidence


def configured_view() -> ConfiguredView | None:
    view = registry_view()
    return view if isinstance(view, ConfiguredView) else None


def is_proven(server: str, info: Mapping[str, Any]) -> bool:
    """Whether the evidence of this probe was proven for this name at this address.

    A server that somebody added at run time passed the gate before its first answer.
    """
    view = configured_view()
    if view is None or not is_configured(server):
        return True
    evidence = _told_release(info)
    return bool(evidence) and view.proven_evidence(server) == evidence


def proven_evidence(server: str) -> str:
    """The evidence whose proof arbora holds for this server; empty without one."""
    view = configured_view()
    return view.proven_evidence(server) if view is not None else ""


class ConnectorChanged(RuntimeError):
    """The connector is no longer what this pass has read and judged."""

    code = "CONNECTOR_CHANGED"


def _enabled_at(name: str) -> str | None:
    """Where the registry has this connector now; ``None`` when it is not enabled."""
    view: Any = registry_view()
    found = view.get(name)
    return found.url if found is not None and found.wanted else None


def require_as_read(name: str, url: str, evidence: str) -> None:
    """Refuse a connector that was switched off, moved or lost its proof meanwhile.

    A group takes a while, so this is asked directly before each import.
    """
    view = registry_view()
    if view is None or not view.loaded:
        return
    if _enabled_at(name) != url or proven_evidence(name) != evidence:
        raise ConnectorChanged(f"{name} has changed since this pass read it")


def proven_report(evidence: str) -> dict[str, Any]:
    """What the release check says about evidence that is proven already."""
    version = read_release_evidence(evidence).version
    return {"state": "proven", "version": version, "verified": True}


def _note_proven(view: ConfiguredView, server: str, report: Mapping[str, Any]) -> None:
    view.unrecorded.pop(server, None)
    if report.get("state") == "published":
        view.unrecorded[server] = ""


def _was_checked(view: ConfiguredView | None, server: str) -> bool:
    return view is not None and server in view.proof_notes


async def _end_failure(
    view: ConfiguredView, registration: ServerRegistration, *, again: bool
) -> None:
    """Record that a release fits now, where the record may say that it does not.

    The first check of a start knows that from the records it has just read.
    """
    if again or registration.proof_failed:
        await view.record_proof(registration.name)


async def prove(gate: ReleaseGate, server: str, evidence: str) -> Mapping[str, Any]:
    """Check the evidence and keep the proof, or raise ``ReleaseVerificationError``."""
    view = configured_view()
    registration = view.get(server) if view is not None else None
    again = _was_checked(view, server)
    report = await _checked(gate, server, evidence)
    if view is not None and registration is not None:
        view.keep_proof(registration, evidence)
        _note_proven(view, server, report)
        await _end_failure(view, registration, again=again)
        publish_fleet_faults(fleet_faults())
    return report


def _until(interrupted: Callable[[], bool], recorder: Any) -> Iterator[Any]:
    """The pending releases; what is left after an interruption waits."""
    for release in list(recorder.pending.values()):
        if interrupted():
            recorder.waiting = True
            return
        yield release


async def record_proven(
    gate: ReleaseGate, interrupted: Callable[[], bool] = lambda: False
) -> None:
    """Have the engine record the releases that arbora has checked (ARBORA-HOST-R037.4).

    One after the other, so that people's calls get their turn. What the engine does not
    take stays pending for the next pass, unless its own record says something else.
    ``interrupted`` says that a pass is due; it goes first, and the rest waits again.
    """
    from arbora.fleet.release_record import ReleaseRecordRefused

    recorder: Any = gate.recorder
    recorder.waiting = False
    for release in _until(interrupted, recorder):
        try:
            await recorder.store(release, gate.send, gate.source_index)
        except ReleaseRecordRefused as refused:
            logger.warning("%s is not recorded yet: %s", release.node, refused.code)
            _note_record(release, refused.code)
            await _compare_with_record(gate, recorder, release)
        else:
            _note_record(release)


def _note_record(release: Any, failure: str | None = None) -> None:
    """Keep for the status and the alert whether the engine has the record now."""
    view = configured_view()
    if view is None:
        return
    for connector in release.connectors & view.unrecorded.keys():
        if failure is None:
            del view.unrecorded[connector]
        else:
            view.unrecorded[connector] = failure
    publish_fleet_faults(fleet_faults())


async def _compare_with_record(gate: ReleaseGate, recorder: Any, release: Any) -> None:
    """Take a connector out when the engine holds another digest for its release."""
    evidence = release.evidence
    try:
        digests = await gate.pins.pinned_digests(
            evidence.distribution, evidence.version
        )
    except Exception:  # what can not be read is no record; it stays pending
        logger.warning("the record of %s is not readable", release.node, exc_info=True)
        return
    if not digests:
        return
    recorder.forget(release)
    _note_record(release)
    if evidence.pin not in digests:
        for connector in sorted(release.connectors):
            await release_refused(connector, "RELEASE_DIGEST_MISMATCH")


async def _checked(gate: ReleaseGate, server: str, evidence: str) -> Mapping[str, Any]:
    """Run the check and note how it ended and how long it took."""
    began = time.monotonic()
    try:
        report = await gate.prove(_Kept(evidence), server)
    except ReleaseVerificationError as refusal:
        await release_refused(server, refusal.code, time.monotonic() - began)
        raise
    note_check(server, time.monotonic() - began)
    return report


def note_check(server: str, took_s: float, refusal: str = "") -> None:
    """Keep for the status how the check of a release ended and how long it took."""
    view = configured_view()
    if view is not None:
        view.proof_notes[server] = {
            "took_ms": round(took_s * 1000),
            "after_s": round(process_age_s(), 1),
            **({"reason": refusal} if refusal else {}),
        }
        publish_fleet_faults(fleet_faults())


def release_proofs() -> dict[str, dict[str, Any]]:
    """Each connector of the fleet file: its release is proven, or why it is not."""
    view = configured_view()
    if view is None:
        return {}
    connectors = [name for name, item in view.configured.items() if _connects(item)]
    return {name: _shown(view, name) for name in sorted(connectors)}


def _connects(item: Any) -> bool:
    return item.kind == ServerClass.CONNECTOR.value


def _proven_row(
    view: ConfiguredView, name: str, note: dict[str, Any]
) -> dict[str, Any]:
    note.pop("reason", None)
    note |= _compared(name)
    if name in view.unrecorded:
        note["record"] = "pending"
    return {"state": "proven", **note}


def _shown(view: ConfiguredView, name: str) -> dict[str, Any]:
    """The proof of a connector, and the tools that it says it does not serve."""
    withheld = view.withheld.get(name)
    more = {"tools_not_served": withheld} if withheld else {}
    return {**_proof_row(view, name), **more, **record_refusal(name)}


def _proof_row(view: ConfiguredView, name: str) -> dict[str, Any]:
    """``proven``, ``failed``, ``was_proven`` or ``unproven``, with the last check."""
    note = dict(view.proof_notes.get(name, {})) | _not_served(view, name)
    failed = view.failed(name)
    if view.proven_evidence(name):
        return _proven_row(view, name, note)
    if failed:
        return {"state": "failed", **note, "reason": failed}
    return _unproven_row(view, name, note)


def _unproven_row(
    view: ConfiguredView, name: str, note: dict[str, Any]
) -> dict[str, Any]:
    if release_state(name) in UNPROVEN_STATES:
        return _proof_runs(name, note)
    # Every start proves again: before the first check nothing is lost.
    lost = name in view.pack_effects and "reason" in note
    state = {True: _LOST, False: UNPROVEN}[lost]
    return {"state": state, "reason": "NOT_CHECKED", **note}


def _proof_runs(name: str, note: dict[str, Any]) -> dict[str, Any]:
    """Listed from the pack that the engine confirms, while the proof is still to come."""
    silent = release_state(name) is ReleaseState.SILENT
    reason = {"reason": "SERVER_SILENT"} if silent else {}
    return {"state": ReleaseState.PROVING.value, **note, **reason}


def _compared(name: str) -> dict[str, str]:
    """How far the lists of a server are compared with the pack that arbora holds."""
    state = release_state(name)
    return {"compared": state.value} if state in _COMPARED else {}


def _not_served(view: ConfiguredView, name: str) -> dict[str, str]:
    """Why a connector is not served although its release is right."""
    if name not in view.damaged:
        return _waits_for_catalog(view, name)
    tried = view.repair_tried.get(name, "")
    return {
        "not_served": "ENGINE_RECORD_DAMAGED",
        "damaged": view.damaged[name],
        "to_do": "import its pack again",
        **({"last_try": tried} if tried else {}),
    }


def _waits_for_catalog(view: ConfiguredView, name: str) -> dict[str, str]:
    """Why a connector is not served although nothing is wrong with it.

    Its pack is known, but not which scopes to ask for.
    """
    waits = name in view.pack_effects and name not in view.pack_scopes
    return {"not_served": "ENGINE_CATALOG_NOT_READ"} if waits else {}


def registration_at(server: str, url: str) -> ServerRegistration | None:
    """How ``server`` is registered now; ``None`` when that is another address."""
    view = configured_view()
    found = view.get(server) if view is not None else None
    return found if found is not None and found.url == url else None


def keep_read_proof(read_from: ServerRegistration | None, evidence: str) -> None:
    """Keep what an onboarding pass verified, for the connector that it read.

    ``read_from`` is the registration from before the read. Whoever serves another address
    since then has not proven anything (ARBORA-FLEET-R041.2.2).
    """
    if read_from is None:
        return
    now = registration_at(read_from.name, read_from.url)
    if now is not None and now.endpoint_fields() == read_from.endpoint_fields():
        keep_proof(now.name, evidence)


def keep_proof(server: str, evidence: str) -> None:
    """Keep the proof of a release for a connector as it is registered now."""
    view = configured_view()
    registration = view.get(server) if view is not None else None
    if view is not None and registration is not None and evidence:
        view.keep_proof(registration, evidence)
        publish_fleet_faults(fleet_faults())


def served_release(server: str) -> str:
    """The release that arbora knows a connector by: the proven one, or the last seen.

    Empty while it was not read since it changed, and for a server without evidence.
    """
    view = configured_view()
    if view is None:
        return ""
    return view.proven_evidence(server) or view.served.get(server, "")


#: The name of what a connector serves that was read and says no release.
_NO_EVIDENCE = "without evidence"


def release_name(server: str) -> str:
    """:func:`served_release`, or that the connector was read and names none.

    Empty only while arbora does not know what the server serves.
    """
    return served_release(server) or (_NO_EVIDENCE if _was_read(server) else "")


def _is_known(server: str) -> bool:
    """Whether a proof or an answer says which release this connector serves."""
    return bool(served_release(server)) or _was_read(server)


def _was_read(server: str) -> bool:
    """Whether arbora knows what this connector serves, also when it names no release."""
    view = configured_view()
    return view is not None and is_configured(server) and server in view.served


async def learned_by_asking(server: str) -> bool:
    """Ask a connector which release it serves; whether arbora knew another one.

    Another process of arbora can know the present release while this one does not yet.
    Calls that wait for the same connector at the same time share one question.
    """
    view = configured_view()
    if view is None or view.ask_again is None or not is_configured(server):
        return False
    asked = view.being_asked.get(server)
    if asked is None or asked.done() or asked.get_loop() is not get_running_loop():
        asked = view.being_asked[server] = create_task(_learns(view, server))
    return await shield(asked)


async def _learns(view: ConfiguredView, server: str) -> bool:
    assert view.ask_again is not None  # nosec B101 - judged by the only caller
    before = release_name(server)
    await view.ask_again(server)
    told = view.served.get(server, "")
    if told and told != served_release(server):
        drop_replaced_proof(server, before, told)
        await view.ask_again(server)
    return release_name(server) != before


def waits_for_its_pack(server: str) -> bool:
    """Whether the proven release is another one than that of the last pack.

    Until then the pack is of the release before, so it does not say what the tools do.
    """
    view = configured_view()
    if view is None:
        return False
    proven = view.proven_evidence(server)
    return bool(proven) and not view.is_pack_release(server, proven)


async def _serves_now(server: str, session: Any, known: str) -> str:
    """The evidence that the server serves; one failed read alone says nothing."""
    first = await read_evidence(server, session)
    return first if first == known else await read_evidence(server, session)


async def drop_changed_proof(server: str, session: Any) -> bool:
    """Drop what is known of a server that now serves another release; whether it does.

    Without a proof it is the release of the last answer: its list is as old. An answer
    that named no release counts too, so a release that comes after it is a change.
    """
    known = served_release(server)
    if not _is_known(server):
        return False
    now = await _serves_now(server, session, known)
    if now == known:
        return False
    drop_replaced_proof(server, known, now)
    return True


def drop_replaced_proof(server: str, evidence: str, now: str = "") -> None:
    """Drop what is known of ``evidence``: the server was seen to serve ``now``.

    Either can be empty, for a release without evidence.
    """
    view = configured_view()
    if view is None or not _is_known(server) or served_release(server) != evidence:
        return
    logger.warning("%s serves another release than before", server)
    view.note_replaced(server, evidence, now)
    view.drop_proof(server)


async def release_refused(server: str, reason: str, took_s: float = 0.0) -> None:
    """Note why there is no proof, and take the connector out when its proof failed.

    A proof that can not be made yet is no failure: the connector stays served.
    """
    view = configured_view()
    registration = view.get(server) if view is not None else None
    if view is None or registration is None:
        return
    if reason in _FAILED:
        logger.error("%s is taken out: its release does not fit: %s", server, reason)
        view.take_out(registration, reason)
        await view.record_proof(server)
        if view.leave is not None:
            await view.leave(server)
    note_check(server, took_s, reason)


def failed_proof(server: str) -> str:
    """The reason when the connector was taken out; empty for every other server."""
    view = configured_view()
    return view.failed(server) if view is not None else ""


def _failure(server: str) -> str:
    """The failed check of this process, else the one that the connector's record names."""
    view = registry_view()
    found = view.get(server) if view is not None else None
    recorded = found.proof_failed if found is not None else ""
    return failed_proof(server) or recorded


def has_pack(server: str) -> bool:
    """Whether the engine or the record of a connector knows a pack of it."""
    view = configured_view()
    found = view.get(server) if view is not None else None
    if view is None or found is None:
        return True  # nobody can say, so nothing is taken from the server alone
    return found.has_pack or server in view.pack_effects or server in view.pack_scopes


def asked_scopes(server: str) -> frozenset[str] | None:
    """The scopes that a connector asks of a caller, also when it is not served now.

    ``None`` when nobody knows them; then only an operator of the fleet learns why.
    """
    view = configured_view()
    found = view.get(server) if view is not None else None
    if view is None or found is None:
        return None
    if found.pack_scopes is not None:
        return frozenset(found.pack_scopes)
    known = view.pack_scopes.get(server)
    return known if found.has_pack or server in view.pack_effects else frozenset()


def may_know(caller: Any, server: str) -> bool:
    """Whether the caller could use a connector whose tools nobody lists now."""
    scopes, asked = caller.effective_scopes, asked_scopes(server)
    return "fleet:control" in scopes or (asked is not None and asked <= scopes)


def known_facts(server: str) -> Facts:
    """What this process knows about the use of a server; nothing without a registry."""
    view = registry_view()
    if view is None:
        return Facts()
    found = view.get(server)
    said = found.facts() if found is not None else Facts()
    known = view.known(server) if isinstance(view, ConfiguredView) else said
    return known | Facts(
        address=refused_address(view, found),
        listener_key=view.listener_keys.get(server, ""),
    )


def taken_out(server: str) -> str:
    """Why a connector is served to nobody, in words; empty for every other server."""
    return admission(known_facts(server)).why


def note_repair(server: str) -> bool:
    """Whether a record of this connector is damaged; notes that its pack is sent again."""
    view = configured_view()
    if view is None or server not in view.damaged_packs:
        return False
    view.repair_tried[server] = datetime.now(UTC).isoformat(timespec="seconds")
    return True


def _damaged() -> list[str]:
    view = configured_view()
    found = view.damaged_packs if view is not None else ()
    return sorted(name or "a record without a name" for name in found)


def release_fields(server: str) -> dict[str, Any]:
    """The mark of one connector for its row in the list."""
    view = configured_view()
    named = view.configured.get(server) if view is not None else None
    if view is None or named is None or not _connects(named):
        return {}
    row = _proof_row(view, server)
    shown = {"not_served", "compared"}
    if row["state"] in ("failed", ReleaseState.PROVING.value):
        shown.add("reason")
    return {"release": row["state"], **{k: v for k, v in row.items() if k in shown}}


def _unrecorded() -> list[str]:
    """The proven connectors whose record the engine has refused so far."""
    view = configured_view()
    late = view.unrecorded if view is not None else {}
    return sorted(name for name, why in late.items() if why)


def _states() -> dict[str, str]:
    return {name: row["state"] for name, row in release_proofs().items()}


def _in_state(states: Mapping[str, str], state: str) -> list[str]:
    return [name for name, found in states.items() if found == state]


def _keys_refused() -> list[str]:
    view = registry_view()
    return sorted(view.listener_keys) if view is not None else []


def _addresses_refused() -> list[str]:
    view = registry_view()
    held = view.snapshot() if view is not None else ()
    return sorted(item.name for item in held if refused_address(view, item))


def fleet_faults() -> dict[str, str]:
    """What an operator is alerted to: the registry's faults, a failed proof, a proof
    that a connector had before and has no more, damaged records in the engine, a server
    that arbora may not reach, and a connector that its listener key does not open."""
    states = _states()
    named = {
        "release_failed": _in_state(states, "failed"),
        "release_lost": _in_state(states, _LOST),
        "release_unrecorded": _unrecorded(),
        "catalog_damaged": _damaged(),
        "address_refused": _addresses_refused(),
        "listener_key_refused": _keys_refused(),
    }
    lost = {source: ", ".join(names) for source, names in named.items() if names}
    return registry_faults() | lost


def _own_effect(annotations: Any) -> dict[str, Any] | None:
    """What a tool says about its effect, and nothing else that it claims."""
    if not isinstance(annotations, Mapping):
        found = {name: getattr(annotations, name, None) for name in _EFFECT_HINTS}
    else:
        found = {name: annotations.get(name) for name in _EFFECT_HINTS}
    return {name: value for name, value in found.items() if value is not None} or None


def _effect(annotations: Any, override: str | None = None) -> str:
    from arbora.fleet.gateway_ops import annotation_effect

    return annotation_effect(annotations, override=override)[0].value


def has_told_its_lists(info: Mapping[str, Any] | None) -> bool:
    """Whether a kept answer holds what the server listed, not its release only."""
    said = info or {"error": "never asked"}
    return not (said.get("error") or said.get(RELEASE_ONLY))


def _told_release(info: Mapping[str, Any]) -> str:
    """The release evidence in an answer; empty without one."""
    return str(info.get(EVIDENCE) or "")


def is_replaced(server: str, info: Mapping[str, Any]) -> bool:
    """Whether this answer is of a release that the connector no longer serves.

    An answer without evidence can be such a one too (ARBORA-FLEET-R101.52).
    """
    view = configured_view()
    former = view.former_releases(server) if view is not None else frozenset()
    return _told_release(info) in former


def release_seen(server: str) -> int:
    """How often arbora learned something new about the release of this server."""
    view = configured_view()
    return view.release_seen.get(server, 0) if view is not None else 0


def is_late(server: str, info: Mapping[str, Any], asked: int | None) -> bool:
    """Whether an answer is of a former release and tells nothing about the present one.

    ``asked`` is :func:`release_seen` from before the question. When nothing was learned
    since, a former release in the answer means that the server went back to it.
    """
    if info.get("error") or not is_replaced(server, info):
        return False  # a fault is kept as one: it is of no release
    if asked != release_seen(server):
        return True
    _went_back(server, _told_release(info))
    return False


def _went_back(server: str, now: str) -> None:
    """The connector serves a former release again, or one without evidence.

    The second is served like every connector without evidence: it is there, it is not
    proven, and its tools ask (ARBORA-FLEET-R101.27).
    """
    view = configured_view()
    if view is None:
        return
    logger.warning("%s serves a former release, or one without evidence", server)
    view.note_replaced(server, served_release(server), now)
    view.drop_proof(server)
    if not now:
        view.unsaid.add(server)


def _pack_counts(server: str, info: Mapping[str, Any]) -> bool:
    """Whether the pack of the release that gave this answer says what its tools do."""
    return is_proven(server, info) and not waits_for_its_pack(server)


def _session_counts(server: str) -> bool:
    """Whether what a connector's own session states counts beside what arbora holds."""
    settled = bool(proven_evidence(server)) and not waits_for_its_pack(server)
    own = policy_for(server).server_class is ServerClass.CONNECTOR
    return own and is_configured(server) and not settled


def states_more(server: str, tool: Any, agreed: str) -> str:
    """The effect that the open session states for ``tool``, when it is stricter.

    Only while no pack of the proven release counts: then what the connector says now
    does, and the list that the call was judged by can be older (ARBORA-FLEET-R101.52).
    """
    if not _session_counts(server):
        return ""
    stated = _effect(_own_effect(getattr(tool, "annotations", None)))
    order = EFFECT_ORDER.index
    return stated if order(stated) > order(agreed) else ""


def note_live_effects(server: str, info: Mapping[str, Any]) -> None:
    """Keep the effect each tool declares now, until the pack of its release is in.

    The engine holds the rows of a connector with a pack, so a probe keeps none. Without
    this a stricter new declaration would not be seen (ARBORA-FLEET-R101.27).
    """
    view = configured_view()
    if view is None or not has_told_its_lists(info):
        return
    view.served[server] = _told_release(info)
    view.heard.add(server)
    if _answer_counts(server, info):
        view.live_effects[server] = declared_effects(info)
        view.proof_mark = object()


def forget_answer(server: str) -> None:
    """The engine holds another pack, so the last answer is older than it."""
    view = configured_view()
    if view is not None:
        view.heard.discard(server)


def _answer_counts(server: str, info: Mapping[str, Any]) -> bool:
    """Whether what a connector says of itself counts, as its pack does not yet."""
    return is_configured(server) and not _pack_counts(server, info)


def declared_effects(info: Mapping[str, Any]) -> dict[str, str]:
    """The effect of each tool as one answer of its server declares it."""
    return {
        str(row.get("name")): _effect(_own_effect(row.get("annotations")))
        for row in info.get("tools") or ()
    }


def live_effect(server: str, tool: str) -> str:
    """The effect the server declares now; one that it does not say is undeclared.

    :data:`UNREAD` until the connector has told its list, and again after its answer was
    dropped because the engine holds another pack: nobody knows then what it declares.
    """
    if _has_told_nothing(server):
        return UNREAD
    return stated_effects(server).get(tool, "destructive")


def is_unread(server: str) -> bool:
    """Whether arbora does not know yet what this connector declares since the start.

    Its proof comes with the same first read, so a proven one was read.
    """
    return _has_told_nothing(server) and not proven_evidence(server)


def _has_told_nothing(server: str) -> bool:
    """Whether arbora holds no answer of this connector that names its tools."""
    view = configured_view()
    own = policy_for(server).server_class is ServerClass.CONNECTOR
    known = view is None or server in view.heard
    return own and is_configured(server) and not known


#: Until it is read a connector's tools count as undeclared, and no call asks a person.
_LIVE: Mapping[str, str] = MappingProxyType({UNREAD: "destructive"})
_MARKS: Mapping[str, str] = MappingProxyType({UNREAD: UNREAD})


def unproven(
    item: CatalogItem, known: str = "read", *, live: str = "read"
) -> CatalogItem:
    """The item of a connector whose release is not proven yet (ARBORA-FLEET-R101.27).

    Its declared effect counts, but never a lower one than ``known``, the effect in its
    last proven pack. Nothing else that it says about itself counts, it gets no service
    identity, and the scopes that the last proven pack asked for stay. ``live`` is the
    effect the server declares now, when the item itself comes from the pack.
    """
    details = {k: v for k, v in (item.details or {}).items() if k not in _CLAIMS}
    said, override, floor = _own_effect(item.annotations), None, None
    if item.kind == "tool":
        own = _effect(said)
        floor = max(own, known, key=EFFECT_ORDER.index)
        effect = max(_LIVE.get(live, live), floor, key=EFFECT_ORDER.index)
        # Without an override a tool with a confirm argument is still planned.
        override = None if effect == own else effect
        details["attended_only"] = effect in _ASKS
    return replace(
        item,
        annotations=said,
        effect_override=override,
        credential_mode="delegated",
        executor_scopes=frozenset(),
        subject_id=None,
        details={**details, "release": _MARKS.get(live, UNPROVEN)},
        unproven_floor=floor,
    )


def as_declared_to(item: CatalogItem, effects: Mapping[str, str]) -> CatalogItem:
    """A tool with a floor, with what its connector declares to the person who calls it.

    The stricter of that and of the pack that arbora holds counts. A tool that the connector
    does not name to this person counts as destructive (ARBORA-FLEET-R101.27).
    """
    floor = item.unproven_floor
    if floor is None:
        return item
    declared = effects.get(item.name, "destructive")
    effect = max(declared, floor, key=EFFECT_ORDER.index)
    override = None if effect == _effect(item.annotations) else effect
    details = _asked_details(item.details or {}, effect, answered=bool(effects))
    return replace(item, effect_override=override, details=details)


def _asked_details(
    details: Mapping[str, Any], effect: str, *, answered: bool
) -> dict[str, Any]:
    """The details after the question; those of a proven release stay as they are.

    A connector that said nothing in time is still being read: nobody is asked about a
    tool of which arbora does not know what it does.
    """
    if not answered:
        return {**details, "release": UNREAD}
    if "release" not in details:
        return dict(details)
    return {**details, "attended_only": effect in _ASKS, "release": UNPROVEN}


#: The effect of each tool in the last proven pack of each connector.
PackEffects = Mapping[str, Mapping[str, str]]
#: The scopes that the last proven pack of each connector asks of a caller.
PackScopes = Mapping[str, frozenset[str]]


def pack_effects(
    servers: Iterable[str], items: Iterable[CatalogItem]
) -> dict[str, dict[str, str]]:
    """The effects of the packs that the engine holds, one entry for each server."""
    found: dict[str, dict[str, str]] = {server: {} for server in servers}
    for item in items:
        if item.kind == "tool":
            effect = _effect(item.annotations, item.effect_override)
            found[item.server or ""][item.name] = effect
    return found


def tool_effect(item: CatalogItem) -> str:
    """The effect of one tool as the catalog states it."""
    return _effect(item.annotations, item.effect_override)


def recorded_effects() -> PackEffects:
    """The effects that the connectors' records keep; they are read at every start."""
    view = configured_view()
    records = view.snapshot() if view is not None else ()
    return {r.name: r.effects for r in records if r.has_pack}


def recorded_scopes() -> PackScopes:
    """The scopes that the connectors' records keep; one without them is left out."""
    view = configured_view()
    records = view.snapshot() if view is not None else ()
    return {
        r.name: frozenset(r.pack_scopes)
        for r in records
        if r.has_pack and r.pack_scopes is not None
    }


def confirmed_effects(server: str) -> Mapping[str, str]:
    """The effects that an administrator confirmed for a connector without a proven pack.

    They count for the address at which the connector was confirmed (R101.40).
    """
    found = _confirmation(server)
    return found.effects if found is not None else {}


def _confirmation(server: str) -> ServerRegistration | None:
    view = configured_view()
    found = view.get(server) if view is not None else None
    given = found is not None and not found.has_pack and bool(found.approved_by)
    return found if given else None


def changed_tools(server: str, digests: Callable[[], Mapping[str, str]]) -> set[str]:
    """The tools that say something else about themselves than when they were confirmed.

    A person confirmed the description and the input schema that they saw. ``digests``
    gives the present ones, and it is asked only for a confirmed connector (R101.40).
    """
    found = _confirmation(server)
    if found is None:
        return set()
    held = held_items(found.approved, digests())
    return {key.partition(":")[2] for key in held if key.startswith("tool:")}


def known_effect(effects: PackEffects, server: str, tool: str) -> str:
    """The effect of a tool in the last proven pack, else the one that was confirmed.

    A tool that neither names asks, whatever its connector says about it.
    """
    pack = effects.get(server)
    known = confirmed_effects(server) if pack is None else pack
    return known.get(tool, "destructive")


def stated_effects(server: str) -> dict[str, str]:
    """The effect that each tool of a connector without a proof states now."""
    view = configured_view()
    return dict(view.live_effects.get(server, {})) if view is not None else {}


def asks_no_more(server: str, tool: str, stated: str) -> bool:
    """Whether the confirmed effect of a tool covers the one that it states now."""
    confirmed = confirmed_effects(server).get(tool)
    order = EFFECT_ORDER.index
    return confirmed is not None and order(stated) <= order(confirmed)


def awaits_confirmation(server: str) -> bool:
    """Whether this connector has neither a proven release nor a proven pack."""
    view = configured_view()
    if view is None or not is_configured(server) or view.proven_evidence(server):
        return False
    return _is_packless(view.get(server), view.pack_effects)


def _is_packless(found: Any, packed: Collection[str]) -> bool:
    if found is None or found.kind != "connector":
        return False  # an administrator admits an outside server, and never its pack
    return not (found.has_pack or found.name in packed)


def with_known_effect(item: CatalogItem, effects: PackEffects) -> CatalogItem:
    """The item with the stricter of its declared and its recorded effect."""
    own = _effect(item.annotations, item.effect_override)
    known = known_effect(effects, item.server or "", item.name)
    effect = max(own, known, key=EFFECT_ORDER.index)
    return item if effect == own else replace(item, effect_override=effect)


def note_catalog(
    effects: PackEffects,
    marked: Iterable[CatalogItem],
    scopes: PackScopes = MappingProxyType({}),
) -> None:
    """Keep what a path without a catalog has to know about the unproven connectors."""
    view = configured_view()
    if view is None:
        return
    unasked: dict[str, set[str]] = {}
    for item in filter(_runs_unasked, marked):
        unasked.setdefault(item.server or "", set()).add(item.name)
    view.pack_effects, view.pack_scopes = effects, scopes
    view.unasked = {name: frozenset(tools) for name, tools in unasked.items()}


def asks_until_proven(server: str, tool: str) -> bool:
    """Whether a call of this tool asks a person because its release is unproven."""
    view = configured_view()
    if view is None or not is_configured(server) or view.proven_evidence(server):
        return False
    return tool not in view.unasked.get(server, ())


def _runs_unasked(item: CatalogItem) -> bool:
    """Whether a tool of an unproven connector runs without a question."""
    return (item.details or {}).get("attended_only") is False
