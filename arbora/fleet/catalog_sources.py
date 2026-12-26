"""Verified fleet, live protocol, and SDK entries as one catalog source."""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import operator
import sys
from collections.abc import Awaitable, Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from functools import partial
from itertools import chain
from typing import Any, cast

from arbora.fleet.admitted_lists import has_no_list_for_all, with_the_entry
from arbora.fleet.catalog_items import (
    CatalogItem,
    CredentialMode,
    connector_items,
    items_from_child_probe,
    items_of_server,
)
from arbora.fleet.configured_fleet import ConfiguredView, is_configured
from arbora.fleet.damaged_records import (
    DamagedRecords,
    nameless,
    note_damaged,
    raised,
)
from arbora.fleet.release_proof import (
    EVIDENCE,
    PackEffects,
    PackScopes,
    changed_tools,
    configured_view,
    is_proven,
    known_effect,
    live_effect,
    note_catalog,
    pack_effects,
    recorded_effects,
    recorded_scopes,
    unproven,
    with_known_effect,
)
from arbora.fleet.server_class import (
    INSTRUCTIONS_KEY,
    ServerClass,
    definition_digests,
    held_items,
    mark_description,
    policy_for,
    tool_needs_approval,
)
from arbora.fleet.server_registry import ServerRegistration, registry_view
from arbora.fleet.settled_effects import ask_until_settled, with_settled_effects

VerifiedRead = Callable[[], Awaitable[Any]]
LiveRead = Callable[[], Awaitable[Mapping[str, Mapping[str, Any]]]]
SdkRead = Callable[[], Awaitable[Iterable[Mapping[str, Any]]]]
ItemsOf = Callable[[str, Mapping[str, Any]], tuple[CatalogItem, ...]]


@dataclass(frozen=True, slots=True)
class _ServerPolicy:
    required_scopes: frozenset[str]
    executor_scopes: frozenset[str]
    credential_mode: CredentialMode
    fleet_effects: Mapping[str, str]
    #: The revision of the engine's record of the connector.
    revision: int = 0


def _decode_manifest_config(body: bytes) -> dict[str, Any]:
    """Decode and unwrap the engine-verified manifest body, no probe input."""
    if len(body) > 4 * 1024 * 1024:
        raise ValueError("fleet manifest exceeds boundary")
    try:
        decoded = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("fleet manifest is not JSON") from exc
    if not isinstance(decoded, dict):
        raise ValueError("fleet manifest must be an object")
    nested = decoded.get("config", decoded.get("mcpServer", decoded))
    if not isinstance(nested, dict):
        raise ValueError("fleet manifest config must be an object")
    return nested


def _decode_credential_mode(
    nested: Mapping[str, Any],
    raw_scopes: frozenset[str],
    executor_scopes: frozenset[str],
) -> CredentialMode:
    mode = nested.get("credential_mode", "delegated")
    if not isinstance(mode, str) or mode not in {"delegated", "service"}:
        raise ValueError("fleet credential_mode is invalid")
    if mode == "service" and not raw_scopes:
        raise ValueError("service child requires declared domain scopes")
    if mode == "service" and not executor_scopes:
        raise ValueError("service child requires executor_scopes")
    return cast(CredentialMode, mode)


def _decode_fleet_effects(nested: Mapping[str, Any]) -> Mapping[str, str]:
    effects = nested.get("fleet_effects", {})
    if (
        not isinstance(effects, dict)
        or len(effects) > 2_048
        or any(
            not isinstance(name, str)
            or not 1 <= len(name) <= 256
            or not isinstance(value, str)
            or value not in {"read", "write", "destructive", "admin"}
            for name, value in effects.items()
        )
    ):
        raise ValueError("fleet_effects are invalid")
    return cast(Mapping[str, str], effects)


def _verified_server_policy(body: bytes) -> _ServerPolicy:
    """Read only engine-verified server content, never live probe metadata."""
    nested = _decode_manifest_config(body)
    raw_scopes = _scopes(nested.get("required_scopes", ()), "required_scopes")
    executor_scopes = _scopes(nested.get("executor_scopes", ()), "executor_scopes")
    mode = _decode_credential_mode(nested, raw_scopes, executor_scopes)
    effects = _decode_fleet_effects(nested)
    return _ServerPolicy(raw_scopes, executor_scopes, mode, effects)


def _scopes(value: Any, field_name: str) -> frozenset[str]:
    if isinstance(value, str):
        value = value.split()
    if not isinstance(value, list | tuple) or any(
        not isinstance(scope, str) or not 1 <= len(scope) <= 128 for scope in value
    ):
        raise ValueError(f"fleet {field_name} are invalid")
    return frozenset(value)


def _admitted_servers(
    snapshot: Any, damaged: DamagedRecords, read: Callable[[Any], _Stored]
) -> tuple[dict[str, _ServerPolicy], dict[str, Any], list[CatalogItem]]:
    """The policy and the subject of each registered server, and all their items.

    One whose content can not be used is taken out by name (ARBORA-FLEET-R051.3).
    """
    admitted: dict[str, _ServerPolicy] = {}
    subjects: dict[str, Any] = {}
    stored: list[CatalogItem] = []
    for server in snapshot.servers:
        if server.registration is None:
            continue
        name = server.component.server_name
        try:
            subject, policy, items = read(server)
        except UnicodeDecodeError:
            damaged.take_out(name, "a text of its pack is not UTF-8")
        except ValueError as fault:  # these name a field and never its value
            damaged.take_out(name, str(fault))
        else:
            admitted[name], subjects[name] = policy, subject
            stored.extend(items)
    return admitted, subjects, stored


def servers_for_scopes(servers: Iterable[Any], scopes: frozenset[str]) -> list[Any]:
    """The servers of a verified snapshot that a caller with ``scopes`` may find.

    One whose stored policy can not be read is left out (ARBORA-FLEET-R051.3).
    """
    if "mcp:discover" not in scopes:
        return []
    return [server for server in servers if _asks_at_most(server, scopes)]


def _asks_at_most(server: Any, scopes: frozenset[str]) -> bool:
    try:
        asked = _verified_server_policy(server.content.body).required_scopes
    except ValueError:  # a text that is not UTF-8 is one too
        return False
    return asked <= scopes


#: The subject and the policy of a stored server, and its items.
_Stored = tuple[Any, _ServerPolicy, tuple[CatalogItem, ...]]


def _read_server(server: Any) -> _Stored:
    subject = getattr(server.component, "component_id", None)
    policy = _verified_server_policy(server.content.body)
    if policy.credential_mode == "service" and not (
        isinstance(subject, str) and subject
    ):
        raise ValueError("service child lacks verified EG subject_id")
    policy = replace(policy, revision=server.component.entry_revision)
    return subject, policy, items_of_server(server)


def _pack_scopes(admitted: Mapping[str, _ServerPolicy]) -> PackScopes:
    """The scopes that the pack of each server asks of a caller."""
    return {name: policy.required_scopes for name, policy in admitted.items()}


def _eg_merged_items(
    items: Iterable[CatalogItem],
    admitted: Mapping[str, _ServerPolicy],
    subjects: Mapping[str, Any],
) -> dict[str, CatalogItem]:
    merged: dict[str, CatalogItem] = {}
    for item in items:
        server = item.server or ""
        policy = admitted[server]
        merged[item.id] = replace(
            item,
            required_scopes=policy.required_scopes,
            credential_mode=policy.credential_mode,
            executor_scopes=policy.executor_scopes,
            subject_id=subjects[server],
            effect_override=policy.fleet_effects.get(item.name),
        )
    return merged


def _secret_arguments(pack: CatalogItem, live: CatalogItem) -> frozenset[str] | None:
    """What the pack and the live tool declare together; unread when neither does."""
    read = [p for p in (pack.secret_arguments, live.secret_arguments) if p is not None]
    return frozenset().union(*read) if read and not live.passed_on else None


def _plain_arguments(pack: CatalogItem, live: CatalogItem) -> frozenset[str]:
    """What the pack calls no secret, as long as the live tool does not say otherwise."""
    if live.passed_on:
        return frozenset()
    return pack.plain_arguments - (live.secret_arguments or frozenset())


def _held(item: CatalogItem, policy: _ServerPolicy) -> tuple[int, int] | None:
    """What a listed item outside the pack is held by; a tool there has no record."""
    return None if item.kind == "tool" else (0, policy.revision)


def _merge_probed_item(
    merged: dict[str, CatalogItem],
    item: CatalogItem,
    *,
    policy: _ServerPolicy,
    subject_id: Any,
) -> None:
    previous = merged.get(item.id)
    if previous is None:
        merged[item.id] = replace(
            item,
            required_scopes=policy.required_scopes,
            credential_mode=policy.credential_mode,
            executor_scopes=policy.executor_scopes,
            subject_id=subject_id,
            effect_override=policy.fleet_effects.get(item.name),
            held=_held(item, policy),
        )
    elif item.kind == "prompt":
        # The listed prompt's role details and arguments (ARBORA-FLEET-R076).
        merged[item.id] = replace(
            previous,
            schema=item.schema or previous.schema,
            details=item.details or previous.details,
        )
    elif item.kind == "tool":
        # A live probe refines the engine's tool contract (ARBORA-FLEET-R072);
        # a field the probe lacks keeps the engine's value.
        merged[item.id] = replace(
            previous,
            schema=item.schema or previous.schema,
            schema_fingerprint=item.schema_fingerprint or previous.schema_fingerprint,
            annotations=(
                item.annotations
                if item.annotations is not None
                else previous.annotations
            ),
            secret_arguments=_secret_arguments(previous, item),
            plain_arguments=_plain_arguments(previous, item),
            passed_on=item.passed_on,
            mints=any((item.mints, previous.mints)),
            sealed=any((item.sealed, previous.sealed)),
        )


#: Probe families whose answer is the server's whole current set of a kind,
#: with the ``catalog_family_errors`` key that voids it (``None``: only the
#: probe's own ``error`` does). Resources are left out: the engine names a
#: pack resource by its entry name and the probe by its URI, so absence from
#: the probe does not prove a resource was withdrawn.
_AUTHORITATIVE_FAMILIES: tuple[tuple[str, str | None, tuple[str, ...]], ...] = (
    ("tools", None, ("tool",)),
    ("native_prompts", "prompts", ("prompt",)),
    ("skills", "resources", ("skill",)),
)


def _answered_kinds(info: Mapping[str, Any]) -> set[str]:
    """The item kinds one good probe answered in full (ARBORA-FLEET-R070.1)."""
    if info.get("error"):
        return set()
    errors = info.get("catalog_family_errors") or {}
    # A probe the process kept slim holds a tool count and no rows (the engine holds
    # the rows): it counts tools without listing them, so it names none to drop.
    slim = bool(info.get("tool_count")) and not info.get("tools")
    return {
        kind
        for family, error_key, kinds in _AUTHORITATIVE_FAMILIES
        if family in info
        and (error_key is None or error_key not in errors)
        and not (slim and family == "tools")
        for kind in kinds
    }


def _drop_unserved(
    merged: dict[str, CatalogItem],
    server: str,
    info: Mapping[str, Any],
    served: set[str],
) -> None:
    """Drop the server's items a full probe no longer lists.

    ARBORA-FLEET-R070.1: a refresh replaces a server's set; a tool, prompt or
    skill the engine still holds from an older pack but the server stopped
    serving is not offered or admitted.
    """
    kinds = _answered_kinds(info)
    stale = [
        item_id
        for item_id, item in merged.items()
        if item.server == server and item.kind in kinds and item_id not in served
    ]
    for item_id in stale:
        del merged[item_id]


def _merge_probed_items(
    merged: dict[str, CatalogItem],
    admitted: Mapping[str, _ServerPolicy],
    subjects: Mapping[str, Any],
    probe: Mapping[str, Mapping[str, Any]],
    items_of: ItemsOf = items_from_child_probe,
) -> None:
    for server, policy in admitted.items():
        info = probe.get(server, {})
        probed = items_of(server, info)
        for item in probed:
            _merge_probed_item(merged, item, policy=policy, subject_id=subjects[server])
        if info:
            _drop_unserved(merged, server, info, {item.id for item in probed})


#: The authority a live server gets when no admitted pack exists for it: the
#: caller's own credentials, no connector scope, no service identity and no
#: effect override. Every tool then reads its effect from its own annotations
#: and an unannotated tool is a write (ARBORA-FLEET-R096).
_UNADMITTED_POLICY = _ServerPolicy(frozenset(), frozenset(), "delegated", {})


def _definition_rows(items: Iterable[CatalogItem]) -> list[dict[str, Any]]:
    """What each served definition tells a model, for its digest."""
    return [
        {
            "kind": item.kind,
            "name": item.name,
            "description": item.description,
            "schema": dict(item.schema),
            "details": dict(item.details or {}),
        }
        for item in items
    ]


def _instructions_of(info: Mapping[str, Any]) -> str:
    """The instructions a server gave in its ``initialize`` result, if any."""
    return str(info.get("instructions") or "")


def _is_held(item: CatalogItem, held: tuple[str, ...]) -> bool:
    """A definition is held when it changed, or when the server's instructions did."""
    return INSTRUCTIONS_KEY in held or f"{item.kind}:{item.name}" in held


def external_definitions(
    server: str, info: Mapping[str, Any]
) -> tuple[tuple[CatalogItem, ...], dict[str, str]]:
    """The items an external server serves and the digest of each (ARBORA-FLEET-R101.3)."""
    probed = items_from_child_probe(server, info)
    return probed, definition_digests(_definition_rows(probed), _instructions_of(info))


def _external_item(item: CatalogItem, registration: ServerRegistration) -> CatalogItem:
    """One external item under the least authority of its admission.

    The server's own annotations are a claim, kept for display and never
    believed: the effect is the one the operator approved, default write.
    """
    claims = dict(item.annotations) if item.annotations else {}
    return replace(
        item,
        description=mark_description(registration.name, item.description),
        required_scopes=frozenset(),
        credential_mode="delegated",
        executor_scopes=frozenset(),
        subject_id=None,
        annotations=None,
        secret_arguments=None,
        effect_override=(
            registration.effects.get(item.name, "write")
            if item.kind == "tool"
            else None
        ),
        details={
            **_inert_details(item),
            "origin": "external",
            "server": registration.name,
            "claimed_annotations": claims,
            "untrusted": True,
            "attended_only": item.kind == "tool"
            and tool_needs_approval(registration, item.name),
        },
    )


#: The prompt fields a harness composes agent and system prompts from: role, goal,
#: topic, tone, style and the agent definition. An external prompt keeps its title
#: and arguments only, so no external text is ever composed into a system prompt
#: or an always-on set (ARBORA-FLEET-R101.7).
_COMPOSING_FIELDS = frozenset({"_meta", "meta"})


def _inert_details(item: CatalogItem) -> dict[str, Any]:
    """The listed details of an external item, without the fields a prompt is composed from."""
    return {k: v for k, v in (item.details or {}).items() if k not in _COMPOSING_FIELDS}


def _held_definitions(
    registration: ServerRegistration, digests: Mapping[str, str]
) -> tuple[str, ...]:
    """The definitions that wait for an operator.

    A server that the deployment names is served as it was first seen; what it changes
    or adds later waits like a change after an admission (ARBORA-FLEET-R101.3).
    """
    return held_items(_accepted(registration, digests), digests)


def _accepted(
    registration: ServerRegistration, digests: Mapping[str, str]
) -> Mapping[str, str]:
    """What a person approved, else what the server served first."""
    if any((registration.approved_by, has_no_list_for_all(registration))):
        return registration.approved
    return _first_seen(registration.name, digests) or registration.approved


def _first_seen(name: str, digests: Mapping[str, str]) -> Mapping[str, str]:
    """What a configured server served first; nothing for a server added later."""
    view = registry_view()
    if isinstance(view, ConfiguredView) and is_configured(name):
        return view.first_sight(name, digests)
    return {}


#: An item as merged, its effect in the last proven pack, the effect that the server
#: declares now, and what is served instead.
_Marked = tuple[CatalogItem, str, str, CatalogItem]


def _mark_unproven(
    merged: dict[str, CatalogItem],
    probe: Mapping[str, Mapping[str, Any]],
    effects: PackEffects,
    before: Mapping[str, _Marked],
) -> dict[str, _Marked]:
    """Serve the items of connectors without a proven release with the mark.

    ``effects`` holds the effects in the last proven packs. ``before`` holds the result
    of the last merge: an unchanged item stays the same.
    """
    marked: dict[str, _Marked] = {}
    waiting = _items_without_proof(merged, probe)
    changed = _changed_since_confirmed(waiting.values(), probe)
    for item_id, item in waiting.items():
        pack = changed.get(item_id, known_effect(effects, item.server or "", item.name))
        live, last = _live_effect(item, probe), before.get(item_id)
        if last is None or last[:3] != (item, pack, live):
            last = (item, pack, live, unproven(item, pack, live=live))
        marked[item_id] = last
        merged[item_id] = last[3]
    return marked


def _changed_since_confirmed(
    items: Iterable[CatalogItem], probe: Mapping[str, Mapping[str, Any]]
) -> dict[str, str]:
    """The tools that count as not confirmed: they changed what they say (R101.40)."""

    def now(server: str) -> dict[str, str]:
        return external_definitions(server, probe.get(server, {}))[1]

    tools = [item for item in items if item.kind == "tool"]
    servers = {item.server or "" for item in tools}
    changed = {name: changed_tools(name, partial(now, name)) for name in servers}
    return {i.id: "destructive" for i in tools if i.name in changed[i.server or ""]}


def _restore_packs(
    merged: dict[str, CatalogItem], effects: PackEffects, scopes: PackScopes
) -> frozenset[str]:
    """Before the first read of the engine catalog the recorded packs count.

    A pack can correct what its connector declares, and it says which scopes a caller
    needs. A connector whose pack has no recorded scopes is not served until the read;
    returns those (ARBORA-FLEET-R101.27).
    """
    waiting = frozenset(effects) - frozenset(scopes)
    for item_id, item in tuple(merged.items()):
        server = item.server or ""
        if server in waiting:
            del merged[item_id]
        elif server in effects:
            known = with_known_effect(item, effects) if item.kind == "tool" else item
            merged[item_id] = replace(known, required_scopes=scopes[server])
    return waiting


def _live_effect(item: CatalogItem, probe: Mapping[str, Mapping[str, Any]]) -> str:
    """What the server declares now for a tool whose row comes from the engine."""
    server = item.server or ""
    info = probe.get(server, {})
    # The item itself carries what the server declares.
    if item.kind != "tool" or info.get("tools"):
        return "read"
    return live_effect(server, item.name)


def _items_without_proof(
    merged: Mapping[str, CatalogItem], probe: Mapping[str, Mapping[str, Any]]
) -> dict[str, CatalogItem]:
    servers = {item.server or "" for item in merged.values()}
    waiting = {
        name
        for name in servers
        if policy_for(name).server_class is ServerClass.CONNECTOR
        and not is_proven(name, probe.get(name, {}))
    }
    return {key: item for key, item in merged.items() if item.server in waiting}


def _without(
    probe: Mapping[str, Mapping[str, Any]],
    out: Mapping[str, str],
    admitted: Mapping[str, _ServerPolicy],
    *,
    blind: bool,
) -> Mapping[str, Mapping[str, Any]]:
    """The probes of the servers that may be served."""
    if not out and not blind:
        return probe
    return {
        server: info
        for server, info in probe.items()
        if server not in out and not (blind and _needs_its_pack(server, admitted))
    }


def _needs_its_pack(server: str, admitted: Mapping[str, _ServerPolicy]) -> bool:
    connector = policy_for(server).server_class is ServerClass.CONNECTOR
    return connector and server not in admitted


def _merge_external_items(
    merged: dict[str, CatalogItem],
    registration: ServerRegistration,
    info: Mapping[str, Any],
) -> tuple[str, ...]:
    """Serve an admitted external server's approved definitions; return the held ones."""
    probed, digests = external_definitions(registration.name, info)
    held = _held_definitions(registration, digests)
    for item in probed:
        if _is_held(item, held):
            continue  # changed or new: held until an operator re-approves it
        merged[item.id] = _external_item(item, registration)
    return held


def _merge_unadmitted_items(
    merged: dict[str, CatalogItem],
    admitted: Mapping[str, _ServerPolicy],
    probe: Mapping[str, Mapping[str, Any]],
    held: dict[str, tuple[str, ...]] | None = None,
    items_of: ItemsOf = items_from_child_probe,
) -> frozenset[str]:
    """Serve a reachable server whose pack the engine has not admitted.

    Tool serving and ontology admission are independent (ARBORA-FLEET-R096):
    a server whose live probe answered is listed, and its tools are callable
    under the caller's own credentials. An external server is served only
    under its approved definitions and effects, and a pending server is not
    served at all (ARBORA-FLEET-R101). Returns the servers served this way.
    """
    served: set[str] = set()
    for server, info in probe.items():
        if server in admitted or not info or info.get("error"):
            continue
        if _serve_by_class(merged, server, info, held, items_of):
            served.add(server)
    return frozenset(served)


def _serve_by_class(
    merged: dict[str, CatalogItem],
    server: str,
    info: Mapping[str, Any],
    held: dict[str, tuple[str, ...]] | None,
    items_of: ItemsOf,
) -> bool:
    """Merge one reachable server's items under its class; whether any were served."""
    policy = policy_for(server)
    serve = {
        ServerClass.CONNECTOR: _merge_unadmitted_connector,
        ServerClass.EXTERNAL: _merge_external_server,
        ServerClass.PENDING: _merge_nothing,
    }[policy.server_class]
    return serve(merged, server, info, policy, held, items_of)


def tools_told_to_one(
    server: str, info: Mapping[str, Any]
) -> Mapping[str, CatalogItem]:
    """The items of a server without a pack, from what it told the person who asks.

    They have the rules that the shared catalog gives such a server: what nobody has
    confirmed asks, and what changed since asks again (ARBORA-IDENTITY-R059.8).
    """
    merged: dict[str, CatalogItem] = {}
    probe = {server: info}
    if _merge_unadmitted_items(merged, {}, probe):
        merged = {**_unconfirmed_tools(server, info), **merged}
    _mark_unproven(merged, probe, {}, {})
    with_the_entry(merged)
    return merged


def _unconfirmed_tools(
    server: str, info: Mapping[str, Any]
) -> Mapping[str, CatalogItem]:
    """The tools of an outside server that a person has to confirm at each call."""
    registration = policy_for(server).registration
    if registration is None or registration.kind != "external":
        return {}
    tools = [i for i in items_from_child_probe(server, info) if i.kind == "tool"]
    return {item.id: _asking_item(item, registration) for item in tools}


def _asking_item(item: CatalogItem, registration: ServerRegistration) -> CatalogItem:
    served = _external_item(item, registration)
    details = {**(served.details or {}), "attended_only": True}
    return replace(served, effect_override="destructive", details=details)


def _merge_nothing(*_ignored: Any) -> bool:
    """A pending server is not served at all (ARBORA-FLEET-R101.1)."""
    return False


def _merge_unadmitted_connector(
    merged: dict[str, CatalogItem],
    server: str,
    info: Mapping[str, Any],
    _policy: Any,
    _held: Any,
    items_of: ItemsOf,
) -> bool:
    # A probed item already carries the least authority of an unadmitted server
    # (``CatalogItem``'s defaults).
    probed = items_of(server, info)
    merged.update((item.id, item) for item in probed)
    return bool(probed)


def _merge_external_server(
    merged: dict[str, CatalogItem],
    server: str,
    info: Mapping[str, Any],
    policy: Any,
    held: dict[str, tuple[str, ...]] | None,
    _items_of: ItemsOf,
) -> bool:
    """An external server is served under its approved definitions and effects."""
    registration = policy.registration
    if registration is None or not registration.wanted:
        return False
    hold = _merge_external_items(merged, registration, info)
    if held is not None and hold:
        held[server] = hold
    return True


def _merge_sdk_items(
    merged: dict[str, CatalogItem], entries: Iterable[Mapping[str, Any]]
) -> None:
    for item in connector_items(entries):
        if item.id in merged:
            raise ValueError(f"duplicate connector item: {item.id}")
        merged[item.id] = item


def _server_record_digest(server: Any) -> str:
    """One digest over the verified engine entries of a server and the digests of their bodies.

    A connector redeploy republishes its pack, which changes this digest
    (ARBORA-FLEET-R040.3). The engine's digest names each body, and the reader
    refuses a body whose digest is not the one of its entry."""
    hasher = hashlib.sha256()
    rows = sorted(
        (
            str(provided.entry.kind),
            str(provided.entry.upstream_name),
            str(getattr(getattr(provided, "content", None), "content_digest", "")),
        )
        for provided in server.provides
    )
    for row in rows:
        hasher.update("\0".join((*row, "")).encode())
    return hasher.hexdigest()


class _OncePerServer[T]:
    """What is made from a stored server, made once for each record object.

    The records are immutable, and :meth:`CombinedFleetSource._kept_records` gives the
    same object until a record changes. A fleet that
    starts is merged after every answer of a server, and most of its records are the
    same then (ARBORA-FLEET-R101.31).
    """

    def __init__(self, make: Callable[[Any], T]) -> None:
        self._make = make
        self._made: dict[str, tuple[Any, T]] = {}

    def __call__(self, server: Any) -> T:
        name = server.component.server_name
        made = self._made.get(name)
        if made is None or made[0] is not server:
            made = self._made[name] = (server, self._make(server))
        return made[1]

    def each(self, snapshot: Any) -> dict[str, T]:
        servers = getattr(snapshot, "servers", ())
        return {server.component.server_name: self(server) for server in servers}


#: The parts of a probe that its items are made from.
_ITEM_PARTS = (
    "tools",
    "native_prompts",
    "resources",
    "resource_templates",
    "skills",
    "error",
    "instructions",
    "catalog_family_errors",
    EVIDENCE,
)


def _parts(info: Mapping[str, Any]) -> tuple[Any, ...]:
    return tuple(info.get(part) for part in _ITEM_PARTS)


def _made_from(
    snapshot: Any, probe: Mapping[str, Mapping[str, Any]]
) -> tuple[Any, ...]:
    """Every object that a merge reads: the snapshot, the probes and the registrations."""
    return (
        snapshot,
        getattr(registry_view(), "proof_mark", None),
        *(
            part
            for server, info in probe.items()
            for policy in (policy_for(server),)
            for part in (
                sys.intern(server),
                policy.server_class,
                policy.registration,
                *_parts(info),
            )
        ),
    )


def _same(left: tuple[Any, ...], right: tuple[Any, ...]) -> bool:
    """Whether both hold the very same objects; a new probe always holds new ones."""
    return len(left) == len(right) and all(map(operator.is_, left, right))


class _ProbedItems:
    """The items of each server's probe, made once per probe (ARBORA-FLEET-R101.31)."""

    def __init__(self) -> None:
        self._made: dict[str, tuple[tuple[Any, ...], tuple[CatalogItem, ...]]] = {}

    def __call__(self, server: str, info: Mapping[str, Any]) -> tuple[CatalogItem, ...]:
        parts, made = _parts(info), self._made.get(server)
        if made is None or not _same(made[0], parts):
            made = self._made[server] = (parts, items_from_child_probe(server, info))
        return made[1]


@dataclass(frozen=True, slots=True)
class _Read:
    """The part of an engine snapshot that a merge uses, for all servers or for one."""

    servers: tuple[Any, ...]
    skipped: tuple[Any, ...] = ()
    unread: bool = False

    @classmethod
    def of(cls, snapshot: Any) -> _Read:
        return cls(
            tuple(snapshot.servers),
            tuple(getattr(snapshot, "skipped", ())),
            bool(getattr(snapshot, "unread", False)),
        )


@dataclass(frozen=True, slots=True)
class _Merged:
    """What a merge gives, before the entries of the SDK."""

    items: dict[str, CatalogItem]
    effects: PackEffects
    scopes: PackScopes
    marked: dict[str, _Marked]
    held: dict[str, tuple[str, ...]]
    unadmitted: frozenset[str]
    damaged: DamagedRecords


def _nothing(_server: str) -> None:
    """Nobody keeps an answer of the server."""


def _owns_its_entries(server: Any) -> bool:
    name = server.component.server_name
    return all(provided.entry.server_name == name for provided in server.provides)


def _unchanged(kept: Any, server: Any) -> Any:
    """The record at hand when the new one says the same; a merge reads no other part."""
    same = (
        kept is not None
        and (kept.registration is None) == (server.registration is None)
        and kept.component == server.component
        and kept.content == server.content
        and kept.provides == server.provides
    )
    return kept if same else server


def _only(name: str, read: _Read, stored: Mapping[str, Any]) -> _Read:
    """The read as if the engine held this server alone."""
    return _Read((stored[name],) if name in stored else (), unread=read.unread)


def _standing(name: str) -> tuple[Any, ...]:
    """Everything that arbora itself knows of a server and a merge reads."""
    view = registry_view()
    known = (view, view is not None and view.loaded, view and view.get(name))
    settled = configured_view()
    if settled is None:
        return known
    return (
        *known,
        settled.proven_evidence(name),
        name in settled.settled,
        settled.settled_release.get(name),
        settled.held_effects.get(name),
        settled.live_effects.get(name),
        settled.first_seen.get(name),
    )


def _together(parts: Iterable[_Merged]) -> _Merged:
    """The parts of servers that share no id, as one."""
    whole = _Merged({}, {}, {}, {}, {}, frozenset(), DamagedRecords())
    effects: dict[str, Mapping[str, str]] = {}
    scopes: dict[str, frozenset[str]] = {}
    unadmitted: set[str] = set()
    for part in parts:
        whole.items.update(part.items)
        whole.marked.update(part.marked)
        whole.held.update(part.held)
        effects.update(part.effects)
        scopes.update(part.scopes)
        unadmitted |= part.unadmitted
    return replace(
        whole, effects=effects, scopes=scopes, unadmitted=frozenset(unadmitted)
    )


class CombinedFleetSource:
    """Admitted servers carry the engine's policy; a reachable server whose pack
    is not admitted is still served under the caller's own credentials.

    EG owns component identity and body. A child probe may fill a tool schema
    or advertise a protocol family that EG does not model. A server with no
    admitted pack gets no connector scope and no service identity
    (ARBORA-FLEET-R096); ontology-driven features still need an admitted pack. SDK entries arrive through a separate
    typed adapter; the caller supplies its verified pack reader.
    """

    def __init__(
        self,
        *,
        verified: VerifiedRead,
        live: LiveRead,
        sdk: SdkRead,
        on_redeploy: Callable[[str], None] = _nothing,
        asks_alone: Callable[[str], bool] = lambda _server: False,
    ):
        self._verified = verified
        self._live = live
        self._sdk = sdk
        self._on_redeploy = on_redeploy
        #: Whether a connector is called as the person who asks (ARBORA-FLEET-R021.5).
        self._asks_alone = asks_alone
        self._digests: dict[str, str] = {}
        self._probed = _ProbedItems()
        self._stored = _OncePerServer(_read_server)
        self._record_digest = _OncePerServer(_server_record_digest)
        #: The record of each stored server, the same object until its content changes.
        self._records: dict[str, Any] = {}
        self._own_entries = _OncePerServer(_owns_its_entries)
        self._marked: dict[str, _Marked] = {}
        #: What each server gave to the last merge, and what that was made from.
        self._parts: dict[str, tuple[tuple[Any, ...], _Merged]] = {}
        #: Requests and the pass of the onboarding read from two loops; one thread merges.
        self._merger = ThreadPoolExecutor(1, thread_name_prefix="catalog-merge")
        #: What the last result was made from, and that result.
        self._last: tuple[tuple[Any, ...], list[Any], tuple[CatalogItem, ...]] | None
        self._last = None
        #: The last read in which every server record named its connector.
        self._named: Any = None
        #: Servers the last read served without an admitted pack.
        self.unadmitted_served: frozenset[str] = frozenset()
        #: External definitions the last read held, by server (ARBORA-FLEET-R101.3).
        self.held: dict[str, tuple[str, ...]] = {}

    def _redeployed(self, digests: Mapping[str, str]) -> set[str]:
        """Servers whose verified record changed since the previous read.

        Their cached live probe predates the redeploy: it is dropped through
        ``on_redeploy`` and left out of this merge, so the engine's current
        record is served until a fresh probe answers (ARBORA-FLEET-R040.3)."""
        return {
            name
            for name, digest in digests.items()
            if name in self._digests and self._digests[name] != digest
        }

    async def __call__(self) -> tuple[CatalogItem, ...]:
        """The merged items; the last result while nothing that it was made from changed.

        Every fleet call reads this several times, so its cost must not grow with the
        fleet (ARBORA-FLEET-R101.31).
        """
        snapshot = await self._verified()
        probe = await self._live()
        sdk = list(await self._sdk())
        kept = self._kept(self._made_from(snapshot, probe), sdk)
        if kept is not None:
            return kept
        # A new state takes up to a second, and the loop of the caller serves others. The
        # caller waits for it: the result before may still show a server that was withdrawn.
        call = contextvars.copy_context().run
        return await asyncio.get_running_loop().run_in_executor(
            self._merger, call, self._merged, snapshot, probe, sdk
        )

    def _made_from(
        self, snapshot: Any, probe: Mapping[str, Mapping[str, Any]]
    ) -> tuple[Any, ...]:
        """Every object that a merge reads, and which stored servers answer per person."""
        servers = getattr(snapshot, "servers", ())
        alone = (self._asks_alone(server.component.server_name) for server in servers)
        return *_made_from(snapshot, probe), *alone

    def _kept(
        self, made_from: tuple[Any, ...], sdk: list[Any]
    ) -> tuple[CatalogItem, ...] | None:
        """The last result, if it was made from exactly this."""
        last = self._last
        if last is not None and _same(last[0], made_from) and last[1] == sdk:
            return last[2]
        return None

    def _merged(
        self, snapshot: Any, probe: Mapping[str, Mapping[str, Any]], sdk: list[Any]
    ) -> tuple[CatalogItem, ...]:
        """Runs in the one thread that merges; who waited for the same state reads it."""
        made_from = self._made_from(snapshot, probe)
        kept = self._kept(made_from, sdk)
        if kept is not None:
            return kept
        items = self._merge(snapshot, probe, sdk)
        self._last = (made_from, sdk, items)
        return items

    def _with_names(self, snapshot: Any) -> tuple[Any, bool]:
        """The snapshot to serve, and whether a connector in it can not be named.

        Nobody knows whose scopes are lost then, so the last read that named every
        connector stays; without one, no connector is served without its pack.
        """
        if not nameless(snapshot):
            self._named = snapshot
        elif self._named is None or getattr(self._named, "unread", False):
            return snapshot, True
        return self._named, False

    def _merge(
        self, snapshot: Any, probe: Mapping[str, Mapping[str, Any]], sdk: list[Any]
    ) -> tuple[CatalogItem, ...]:
        named, blind = self._with_names(snapshot)
        read = self._kept_records(_Read.of(named))
        digests = self._record_digest.each(read)
        redeployed = self._redeployed(digests)
        # First, so that this merge does not judge a tool by the answer before.
        self._drop_answers(redeployed)
        probe = {k: v for k, v in probe.items() if k not in redeployed}
        found = self._found(read, probe, blind=blind)
        self._digests = digests
        self._note(found)
        merged = dict(found.items)
        _merge_sdk_items(merged, sdk)
        return tuple(merged[name] for name in sorted(merged))

    def _found(
        self, read: _Read, probe: Mapping[str, Mapping[str, Any]], *, blind: bool
    ) -> _Merged:
        """Server by server where that is possible, else all of them together."""
        found = None if blind else self._server_by_server(read, probe)
        if found is not None:
            return found
        return self._merge_all(read, probe, recorded_effects(), blind=blind)

    def _drop_answers(self, redeployed: Iterable[str]) -> None:
        for name in sorted(redeployed):
            self._on_redeploy(name)

    def _note(self, found: _Merged) -> None:
        """Keep what the paths without a catalog and the next merge have to know."""
        self.unadmitted_served, self.held = found.unadmitted, found.held
        self._marked = found.marked
        note_damaged(found.damaged)
        marked = map(operator.itemgetter(3), found.marked.values())
        note_catalog(found.effects, marked, found.scopes)

    def _kept_records(self, read: _Read) -> _Read:
        """The read with the record at hand for each server that has not changed.

        Every read of the engine makes new records, also when one server was added.
        """
        before = self._records
        servers = tuple(
            _unchanged(before.get(server.component.server_name), server)
            for server in read.servers
        )
        self._records = {server.component.server_name: server for server in servers}
        return replace(read, servers=servers)

    def _server_by_server(
        self, read: _Read, probe: Mapping[str, Mapping[str, Any]]
    ) -> _Merged | None:
        """Merge each server by itself and only those that changed (R101.31).

        ``None`` when the servers have to be judged together: a damaged record can
        concern any of them, and two servers may claim one id.
        """
        stored = {server.component.server_name: server for server in read.servers}
        if not self._separate(read, chain(stored, probe)):
            return None
        recorded = recorded_effects() if read.unread else {}
        self._parts = {
            name: self._part(name, _only(name, read, stored), probe, recorded)
            for name in dict.fromkeys(chain(stored, probe, recorded))
        }
        return _together(part for _, part in self._parts.values())

    def _part(
        self,
        name: str,
        read: _Read,
        probe: Mapping[str, Mapping[str, Any]],
        recorded: PackEffects,
    ) -> tuple[tuple[Any, ...], _Merged]:
        """What one server gives and what that was made from; the last one if it holds."""
        own = {name: probe[name]} if name in probe else {}
        made_from = (
            *read.servers,
            read.unread,
            bool(own.get(name)),
            self._asks_alone(name),
            *_standing(name),
            *_parts(own.get(name, {})),
        )
        made = self._parts.get(name)
        if made is not None and _same(made[0], made_from):
            return made
        known = {name: recorded[name]} if name in recorded else {}
        return made_from, self._merge_all(read, own, known, blind=False)

    def _separate(self, read: _Read, names: Iterable[str]) -> bool:
        """Whether each record is sound and no id can belong to two servers.

        An id holds the name of its server up to the first slash.
        """
        servers = [server.component.server_name for server in read.servers]
        if read.skipped or len(set(servers)) < len(servers):
            return False
        if any("/" in name for name in names):
            return False
        return all(self._own_entries(s) and self._is_readable(s) for s in read.servers)

    def _is_readable(self, server: Any) -> bool:
        try:
            return server.registration is None or bool(self._stored(server))
        except ValueError:  # the merge of all of them names the fault
            return False

    def _merge_all(
        self,
        read: _Read,
        probe: Mapping[str, Mapping[str, Any]],
        recorded: PackEffects,
        *,
        blind: bool,
    ) -> _Merged:
        """Merge these servers in one go; ``recorded`` counts before the first read."""
        damaged = DamagedRecords.of(read)
        admitted, subjects, stored = _admitted_servers(read, damaged, self._stored)
        probe = _without(probe, damaged.out, admitted, blind=blind)
        merged = _eg_merged_items(stored, admitted, subjects)
        effects: PackEffects = pack_effects(admitted, merged.values())
        scopes = _pack_scopes(admitted)
        _merge_probed_items(merged, admitted, subjects, probe, self._probed)
        held: dict[str, tuple[str, ...]] = {}
        unadmitted = _merge_unadmitted_items(
            merged, admitted, probe, held, self._probed
        )
        if read.unread:  # the records keep what the packs say
            known = recorded_scopes()
            scopes = {name: known[name] for name in recorded if name in known}
            effects = recorded
            unadmitted -= _restore_packs(merged, effects, scopes)
        effects = raised(effects, damaged.asking(merged, stored))
        effects = with_settled_effects(merged, effects)
        ask_until_settled(merged, self._asks_alone)
        marked = _mark_unproven(merged, probe, effects, self._marked)
        with_the_entry(merged)
        return _Merged(merged, effects, scopes, marked, held, unadmitted, damaged)
