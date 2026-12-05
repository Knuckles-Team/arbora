"""Service endpoints in the host inventory: lifecycle, routing rules and writer (ARBORA-DEPLOY-R604).

The host inventory file at ``INFRA_INVENTORY_PATH`` lists the services of each
host. A service entry with a ``kind`` field is an endpoint entry: it persists
``state`` and ``state_since`` and may carry ``role`` and ``endpoint``. This
module owns the state machine, the routing rules over the entries, the role
reference resolver and the one writer that sets ``state`` and ``state_since``.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Any

import yaml

ENDPOINT_MACHINE = "service_endpoint"
ENDPOINT_TRANSITION_ILLEGAL = "ENDPOINT_TRANSITION_ILLEGAL"
ROLE_REF_PREFIX = "inventory://"
_MAX_BYTES = 8 * 1024 * 1024


# --------------------------------------------------------------------------- #
# The machine (ARBORA-DEPLOY-R604.1)
# --------------------------------------------------------------------------- #
class EndpointState(StrEnum):
    PLANNED = "planned"
    DEPLOYING = "deploying"
    SERVING = "serving"
    DRAINING = "draining"
    RETIRED = "retired"


class EndpointEvent(StrEnum):
    DEPLOY = "deploy"
    ABANDON = "abandon"
    VERIFY = "verify"
    FAIL = "fail"
    DRAIN = "drain"
    RESUME = "resume"
    RETIRE = "retire"


@dataclass(frozen=True, slots=True)
class EndpointEdge:
    edge_id: str
    source: EndpointState
    event: EndpointEvent
    target: EndpointState


_S = EndpointState
_E = EndpointEvent
ENDPOINT_INITIAL = _S.PLANNED
ENDPOINT_TERMINALS = frozenset({_S.RETIRED})
ENDPOINT_EDGES: tuple[EndpointEdge, ...] = (
    EndpointEdge("E01", _S.PLANNED, _E.DEPLOY, _S.DEPLOYING),
    EndpointEdge("E02", _S.PLANNED, _E.ABANDON, _S.RETIRED),
    EndpointEdge("E03", _S.DEPLOYING, _E.VERIFY, _S.SERVING),
    EndpointEdge("E04", _S.DEPLOYING, _E.FAIL, _S.PLANNED),
    EndpointEdge("E05", _S.SERVING, _E.DRAIN, _S.DRAINING),
    EndpointEdge("E06", _S.DRAINING, _E.RESUME, _S.SERVING),
    EndpointEdge("E07", _S.DRAINING, _E.RETIRE, _S.RETIRED),
)
_BY_PAIR = MappingProxyType({(e.source, e.event): e for e in ENDPOINT_EDGES})


class IllegalEndpointTransition(RuntimeError):
    """The machine refused an event (``ENDPOINT_TRANSITION_ILLEGAL``)."""

    code = ENDPOINT_TRANSITION_ILLEGAL
    machine = ENDPOINT_MACHINE

    def __init__(self, from_state: EndpointState, event: EndpointEvent) -> None:
        self.from_state = from_state
        self.event = event
        self.allowed = tuple(
            sorted(e.event.value for e in ENDPOINT_EDGES if e.source is from_state)
        )
        super().__init__(
            f"endpoint in state {from_state.value!r} refuses {event.value!r}; "
            f"allowed: {', '.join(self.allowed) or 'none'}"
        )


def transition(state: EndpointState, event: EndpointEvent) -> EndpointState:
    """The one transition function of the service endpoint machine."""
    edge = _BY_PAIR.get((state, event))
    if edge is None:
        raise IllegalEndpointTransition(state, event)
    return edge.target


# --------------------------------------------------------------------------- #
# The inventory entries
# --------------------------------------------------------------------------- #
class EndpointRole(StrEnum):
    PRIMARY = "primary"
    FALLBACK = "fallback"


class InventoryRefused(Exception):
    """A typed inventory refusal; ``code`` is the wire code."""

    def __init__(self, code: str, **details: Any) -> None:
        super().__init__(code)
        self.code = code
        self.details = details


@dataclass(frozen=True, slots=True)
class RoutingViolation:
    host: str
    service: str
    code: str


@dataclass(frozen=True, slots=True)
class EndpointEntry:
    host: str
    service: str
    kind: str
    state: str
    state_since: str
    role: str
    endpoint: str


def inventory_digest(raw: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def read_inventory_bytes(path: str | Path | None) -> bytes:
    """The inventory file bytes; ``INVENTORY_UNCONFIGURED`` when no usable path."""
    if not path or not str(path).strip():
        raise InventoryRefused("INVENTORY_UNCONFIGURED")
    target = Path(str(path)).expanduser().resolve()
    try:
        with target.open("rb") as stream:
            raw = stream.read(_MAX_BYTES + 1)
    except OSError as exc:
        raise InventoryRefused("INVENTORY_UNCONFIGURED") from exc
    if len(raw) > _MAX_BYTES:
        raise InventoryRefused("INVENTORY_UNCONFIGURED")
    return raw


def load_inventory(raw: bytes) -> Mapping[str, Any]:
    try:
        loaded = yaml.safe_load(raw.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise InventoryRefused("INVENTORY_UNCONFIGURED") from exc
    if not isinstance(loaded, Mapping):
        raise InventoryRefused("INVENTORY_UNCONFIGURED")
    return loaded


def _host_maps(inventory: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    """Every ``hosts`` mapping; a top-level key without ``hosts`` is skipped."""
    if isinstance(inventory.get("hosts"), Mapping):
        yield inventory["hosts"]
    for key, value in inventory.items():
        if key != "hosts" and isinstance(value, Mapping):
            if isinstance(value.get("hosts"), Mapping):
                yield value["hosts"]


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (date, datetime)):
        return value.isoformat()[:10]
    return str(value)


def _services_listed(body: Any) -> list[Any]:
    services = body.get("services") if isinstance(body, Mapping) else None
    return services if isinstance(services, list) else []


def _service_maps(
    inventory: Mapping[str, Any],
) -> Iterator[tuple[str, Mapping[str, Any]]]:
    """``(host, service mapping)`` for every service that carries a ``kind``."""
    for hosts in _host_maps(inventory):
        for host, body in hosts.items():
            for service in _services_listed(body):
                if isinstance(service, Mapping) and service.get("kind"):
                    yield str(host), service


def _entry(host: str, service: Mapping[str, Any]) -> EndpointEntry:
    return EndpointEntry(
        host=host,
        service=_text(service.get("name")),
        kind=_text(service.get("kind")),
        state=_text(service.get("state")),
        state_since=_text(service.get("state_since")),
        role=_text(service.get("role")),
        endpoint=_text(service.get("endpoint")),
    )


def endpoint_entries(inventory: Mapping[str, Any]) -> list[EndpointEntry]:
    """Every service entry that carries a ``kind``, in file order."""
    return [_entry(host, service) for host, service in _service_maps(inventory)]


_STATES = frozenset(s.value for s in EndpointState)
_ROLES = frozenset(r.value for r in EndpointRole)
_SERVING = EndpointState.SERVING.value
_RETIRED = EndpointState.RETIRED.value
#: Each per-entry rule: its code and the condition under which the entry breaks it.
_ENTRY_RULES: tuple[tuple[str, Callable[[EndpointEntry], bool]], ...] = (
    ("STATE_UNKNOWN", lambda e: e.state not in _STATES),
    ("ROLE_UNKNOWN", lambda e: bool(e.role) and e.role not in _ROLES),
    ("STATE_SINCE_MISSING", lambda e: not e.state_since),
    ("ROLE_NOT_SERVING", lambda e: bool(e.role) and e.state != _SERVING),
    ("SERVING_WITHOUT_ENDPOINT", lambda e: e.state == _SERVING and not e.endpoint),
    ("RETIRED_HAS_ENDPOINT", lambda e: e.state == _RETIRED and bool(e.endpoint)),
)


def _entry_violations(entry: EndpointEntry) -> list[str]:
    return [code for code, broken in _ENTRY_RULES if broken(entry)]


def _primary_violation(group: list[EndpointEntry]) -> list[RoutingViolation]:
    primaries = [e for e in group if e.role == EndpointRole.PRIMARY.value]
    if len(primaries) == 1:
        return []
    anchor = (primaries or [e for e in group if e.role])[0]
    return [RoutingViolation(anchor.host, anchor.service, "PRIMARY_COUNT")]


def _fallback_violation(group: list[EndpointEntry]) -> list[RoutingViolation]:
    fallbacks = [e for e in group if e.role == EndpointRole.FALLBACK.value]
    if len(fallbacks) <= 1:
        return []
    return [RoutingViolation(fallbacks[1].host, fallbacks[1].service, "FALLBACK_COUNT")]


def _kind_violations(group: list[EndpointEntry]) -> list[RoutingViolation]:
    """The primary and fallback count rules of one kind that routes by role."""
    if not any(e.role for e in group):
        return []
    return _primary_violation(group) + _fallback_violation(group)


def routing_violations(inventory: Mapping[str, Any]) -> list[RoutingViolation]:
    """Every routing rule an inventory breaks, each kind checked separately."""
    entries = endpoint_entries(inventory)
    violations = [
        RoutingViolation(e.host, e.service, code)
        for e in entries
        for code in _entry_violations(e)
    ]
    for kind in sorted({e.kind for e in entries}):
        violations.extend(_kind_violations([e for e in entries if e.kind == kind]))
    return violations


def violation_count(path: str | Path | None) -> int | None:
    """The doctor's count; ``None`` when the file is not a readable mapping."""
    try:
        return len(routing_violations(load_inventory(read_inventory_bytes(path))))
    except InventoryRefused:
        return None


# --------------------------------------------------------------------------- #
# Role references (ARBORA-DEPLOY-R604.5)
# --------------------------------------------------------------------------- #
def resolve_role_ref(value: str, path: str | Path | None) -> str:
    """Replace ``inventory://<kind>/<role>`` with the serving entry's endpoint.

    A literal address is returned unchanged.
    """
    if not value.startswith(ROLE_REF_PREFIX):
        return value
    kind, _, role = value[len(ROLE_REF_PREFIX) :].partition("/")
    entries = endpoint_entries(load_inventory(read_inventory_bytes(path)))
    for entry in entries:
        if (
            entry.kind == kind
            and entry.role == role
            and entry.state == EndpointState.SERVING.value
            and entry.endpoint
        ):
            return entry.endpoint
    raise InventoryRefused("INVENTORY_ROLE_UNRESOLVED", kind=kind, role=role)


def _resolved_model(model: Any, path: str | Path | None) -> Any:
    """One model entry with its ``base_url`` and ``fallback.base_url`` references resolved."""
    if isinstance(model, Mapping):
        entry = dict(model)
        base = entry.get("base_url")
        if isinstance(base, str):
            entry["base_url"] = resolve_role_ref(base, path)
        if entry.get("fallback") is not None:
            entry["fallback"] = _resolved_model(entry["fallback"], path)
        return entry
    base = getattr(model, "base_url", None)
    if isinstance(base, str) and base.startswith(ROLE_REF_PREFIX):
        model.base_url = resolve_role_ref(base, path)
    if getattr(model, "fallback", None) is not None:
        _resolved_model(model.fallback, path)
    return model


def resolve_model_role_refs(models: list[Any], path: str | Path | None) -> list[Any]:
    """The model list with every role reference replaced; a literal address is unchanged."""
    return [_resolved_model(model, path) for model in models]


# --------------------------------------------------------------------------- #
# The writer (ARBORA-DEPLOY-R604.4)
# --------------------------------------------------------------------------- #
def _hosts_nodes(root: yaml.Node) -> list[yaml.Node]:
    """Every ``hosts`` node: at the top level and one mapping down."""
    found: list[yaml.Node] = []
    for key, value in root.value:
        if getattr(key, "value", None) == "hosts":
            found.append(value)
        elif isinstance(value, yaml.MappingNode):
            found.extend(v for k, v in value.value if k.value == "hosts")
    return found


def _services_of(host: yaml.Node) -> Iterator[yaml.MappingNode]:
    if not isinstance(host, yaml.MappingNode):
        return
    for key, services in host.value:
        if key.value == "services" and isinstance(services, yaml.SequenceNode):
            yield from (i for i in services.value if isinstance(i, yaml.MappingNode))


def _service_nodes(root: yaml.Node) -> Iterator[tuple[str, yaml.MappingNode]]:
    """``(host, service mapping node)`` for each service of each host, in file order."""
    if not isinstance(root, yaml.MappingNode):
        return
    for hosts in _hosts_nodes(root):
        if not isinstance(hosts, yaml.MappingNode):
            continue
        for host_key, host in hosts.value:
            for item in _services_of(host):
                yield str(host_key.value), item


def _field(node: yaml.MappingNode, name: str) -> yaml.Node | None:
    for key, value in node.value:
        if key.value == name:
            return value
    return None


def _render(old: yaml.Node | None, value: str) -> str:
    """The new scalar, in the quote style of the one it replaces."""
    style = getattr(old, "style", None)
    if style == '"':
        return f'"{value}"'
    if style == "'":
        return f"'{value}'"
    return value


def _target_node(text: str, host: str, service: str) -> yaml.MappingNode:
    root = yaml.compose(text)
    for node_host, node in _service_nodes(root) if root is not None else ():
        name = _field(node, "name")
        if (
            node_host == host
            and _field(node, "kind") is not None
            and name is not None
            and str(name.value) == service
        ):
            if node.flow_style:
                raise InventoryRefused(
                    "INVENTORY_UNWRITABLE", reason="flow style entry"
                )
            return node
    raise InventoryRefused("ENDPOINT_NOT_FOUND", host=host, service=service)


def _insert_after(
    lines: list[str], target: yaml.MappingNode, inserts: list[str]
) -> None:
    last = max(v.end_mark.line for _k, v in target.value)
    if target.value and target.value[-1][1].end_mark.column == 0:
        last -= 1
    indent = " " * target.start_mark.column
    lines[last + 1 : last + 1] = [indent + item for item in inserts]


def write_endpoint_state(
    raw: bytes, host: str, service: str, state: EndpointState, since: str
) -> bytes:
    """The inventory bytes with ``state`` and ``state_since`` set on one entry.

    Only those two lines change; comments, key order and quoting stay. A missing
    field is inserted after the entry's last key line.
    """
    text = raw.decode("utf-8")
    target = _target_node(text, host, service)
    lines = text.split("\n")
    inserts: list[str] = []
    for name, value in (("state", state.value), ("state_since", since)):
        node = _field(target, name)
        if node is None:
            inserts.append(f"{name}: {value}")
            continue
        line, start, end = (
            node.start_mark.line,
            node.start_mark.column,
            node.end_mark.column,
        )
        lines[line] = lines[line][:start] + _render(node, value) + lines[line][end:]
    if inserts:
        _insert_after(lines, target, inserts)
    return "\n".join(lines).encode("utf-8")


def replace_atomically(path: str | Path, data: bytes) -> None:
    """Replace the file (or the target of a symbolic link) through a temp file and rename."""
    target = Path(str(path)).expanduser().resolve()
    mode = target.stat().st_mode & 0o7777
    temp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        with temp.open("wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        temp.chmod(mode)
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


def today() -> str:
    return datetime.now(UTC).date().isoformat()


__all__ = [
    "ENDPOINT_EDGES",
    "ENDPOINT_INITIAL",
    "ENDPOINT_TERMINALS",
    "ENDPOINT_TRANSITION_ILLEGAL",
    "EndpointEdge",
    "EndpointEntry",
    "EndpointEvent",
    "EndpointRole",
    "EndpointState",
    "IllegalEndpointTransition",
    "InventoryRefused",
    "RoutingViolation",
    "endpoint_entries",
    "inventory_digest",
    "load_inventory",
    "read_inventory_bytes",
    "replace_atomically",
    "resolve_model_role_refs",
    "resolve_role_ref",
    "routing_violations",
    "transition",
    "violation_count",
    "write_endpoint_state",
]
