"""Pure Markdown description of one machine (ARBORA-OPS-R959.9).

``facts_from_rows`` folds the graph rows of one machine (its subject, parts,
observers and transition records) into ``MachineFacts``. ``render_machine_markdown``
is a pure function of those facts: it reads no clock, no environment and no
network. Table rows sort by natural key, so the same facts give the same bytes.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

#: Part-owner relation, section heading and column set of each part kind.
_PART_RELATIONS = {
    "hasProcessor": "processor",
    "hasMemoryModule": "memory",
    "hasStorageDevice": "storage",
    "hasNetworkInterface": "interface",
    "hasNetworkBond": "bond",
    "hasAccelerator": "accelerator",
    "hasManagementController": "management",
}
NONE_RECORDED = "None recorded."
_GIB = 1073741824

CORE_NAMESPACE = "https://knuckles-team.github.io/ontology/core#"
_HOST_PATTERN = r"^[a-z0-9][a-z0-9-]{0,62}$"
_IRI_PATTERN = r"^urn:machine:(uuid|serial|bmc|host):[0-9a-f]{32}$"
#: A validated host name or machine IRI; anything else is refused before a query.
MACHINE_PATTERN = f"(?:{_HOST_PATTERN[1:-1]})|(?:{_IRI_PATTERN[1:-1]})"

#: The one fixed query: the canonical machine, its parts, its observers and its
#: transition records. ``{selector}`` is replaced by a validated fragment only.
MACHINE_FACTS_QUERY = (
    f"PREFIX core: <{CORE_NAMESPACE}>\n"
    "SELECT ?s ?p ?o WHERE {{\n"
    "  {{ SELECT ?m WHERE {{ ?m core:identityTier ?tier . {selector} }} }}\n"
    "  {{ {{ BIND(?m AS ?s) ?s ?p ?o }}\n"
    "    UNION {{ ?m ?owns ?s . ?s ?p ?o .\n"
    "      VALUES ?owns {{ core:hasProcessor core:hasMemoryModule core:hasStorageDevice"
    " core:hasNetworkInterface core:hasNetworkBond core:hasAccelerator"
    " core:hasManagementController }} }}\n"
    "    UNION {{ ?s core:observes ?m . ?s ?p ?o }}\n"
    "    UNION {{ ?s core:transitionOf ?m . ?s ?p ?o }} }}\n"
    "}}"
)

Row = tuple[str, str, Any]
Props = Mapping[str, Any]


@dataclass(frozen=True)
class MachineFacts:
    """The facts of one machine as property maps, grouped by kind."""

    iri: str
    machine: Props
    parts: Mapping[str, tuple[Props, ...]] = field(default_factory=dict)
    observers: tuple[Props, ...] = ()
    transitions: tuple[Props, ...] = ()


def _local(term: str) -> str:
    """The local name of an IRI or prefixed term."""
    return str(term).rsplit("#", 1)[-1].rsplit("/", 1)[-1].rsplit(":", 1)[-1]


def facts_from_rows(rows: Iterable[Row]) -> MachineFacts:
    """Fold ``(subject, predicate, object)`` rows of one machine into facts."""
    props: dict[str, dict[str, list[Any]]] = defaultdict(lambda: defaultdict(list))
    edges: list[tuple[str, str, str]] = []
    for subject, predicate, obj in rows:
        name = _local(predicate)
        if name == "type":
            continue
        if name in _PART_RELATIONS or name in ("observes", "transitionOf"):
            edges.append((str(subject), name, str(obj)))
        else:
            props[str(subject)][name].append(obj)
    machine_iri = next(
        (s for s, values in sorted(props.items()) if "identityTier" in values), ""
    )
    if not machine_iri:
        raise ValueError("no row carries identityTier")

    def flat(subject: str) -> dict[str, Any]:
        return {
            key: (values[0] if len(values) == 1 else sorted(values, key=str))
            for key, values in props.get(subject, {}).items()
        }

    parts: dict[str, list[Props]] = defaultdict(list)
    observers: list[Props] = []
    transitions: list[Props] = []
    for source, name, target in edges:
        if name in _PART_RELATIONS and source == machine_iri:
            parts[_PART_RELATIONS[name]].append(flat(target))
        elif name == "observes" and target == machine_iri:
            observers.append(flat(source))
        elif name == "transitionOf" and target == machine_iri:
            transitions.append(flat(source))
    return MachineFacts(
        iri=machine_iri,
        machine=flat(machine_iri),
        parts={kind: tuple(items) for kind, items in parts.items()},
        observers=tuple(observers),
        transitions=tuple(transitions),
    )


def _gib(value: Any) -> str:
    """Bytes in GiB with one decimal, by integer arithmetic."""
    tenths = int(value) * 10 // _GIB
    return f"{tenths // 10}.{tenths % 10} GiB"


def _text(value: Any) -> str:
    if value is None or value == "":
        return "-"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value) or "-"
    return str(value).replace("|", "\\|").replace("\n", " ")


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _table(headers: tuple[str, ...], rows: list[tuple[str, ...]]) -> list[str]:
    if not rows:
        return [NONE_RECORDED]
    lines = [
        "| " + " | ".join(headers) + " |",
        "|" + "|".join("---" for _ in headers) + "|",
    ]
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    return lines


def _sorted(items: Iterable[Props], key: Any) -> list[Props]:
    return sorted(items, key=key)


def _s(props: Props, name: str) -> str:
    return _text(props.get(name))


def _sections(facts: MachineFacts) -> list[tuple[str, list[str]]]:
    part = facts.parts

    def of(kind: str) -> tuple[Props, ...]:
        return part.get(kind, ())

    cpu = _sorted(of("processor"), lambda p: (_int(p.get("socketIndex")), str(p)))
    mem = _sorted(of("memory"), lambda p: (str(p.get("componentSlot", "")), str(p)))
    disks = _sorted(of("storage"), lambda p: (str(p.get("deviceName", "")), str(p)))
    nics = _sorted(of("interface"), lambda p: (str(p.get("interfaceName", "")), str(p)))
    bonds = _sorted(of("bond"), lambda p: (str(p.get("bondName", "")), str(p)))
    accel = _sorted(
        of("accelerator"),
        lambda p: (str(p.get("acceleratorKind", "")), str(p.get("pciAddress", ""))),
    )
    mgmt = _sorted(of("management"), lambda p: (str(p.get("controllerId", "")), str(p)))
    seen = _sorted(
        facts.observers,
        lambda p: (str(p.get("connector", "")), str(p.get("probeKind", "")), str(p)),
    )
    history = _sorted(
        facts.transitions,
        lambda p: (str(p.get("observedAt", "")), str(p.get("appliedEdgeId", ""))),
    )
    return [
        (
            "Processors",
            _table(
                ("Socket", "Model", "Cores", "Threads"),
                [
                    (
                        _s(p, "socketIndex"),
                        _s(p, "model"),
                        _s(p, "coreCount"),
                        _s(p, "threadCount"),
                    )
                    for p in cpu
                ],
            ),
        ),
        (
            "Memory modules",
            _table(
                ("Slot", "Size", "Model", "Serial"),
                [
                    (
                        _s(p, "componentSlot"),
                        _gib(p["capacityBytes"]) if "capacityBytes" in p else "-",
                        _s(p, "model"),
                        _s(p, "serialNumber"),
                    )
                    for p in mem
                ],
            ),
        ),
        (
            "Storage devices",
            _table(
                ("Device", "Medium", "Size", "Model", "Serial"),
                [
                    (
                        _s(p, "deviceName"),
                        _s(p, "storageMedium"),
                        _gib(p["capacityBytes"]) if "capacityBytes" in p else "-",
                        _s(p, "model"),
                        _s(p, "serialNumber"),
                    )
                    for p in disks
                ],
            ),
        ),
        (
            "Network interfaces",
            _table(
                ("Interface", "MAC", "Speed (Mb/s)", "Link"),
                [
                    (
                        _s(p, "interfaceName"),
                        _s(p, "macAddress"),
                        _s(p, "speedMegabits"),
                        _s(p, "linkState"),
                    )
                    for p in nics
                ],
            ),
        ),
        (
            "Network bonds",
            _table(
                ("Bond", "Mode"),
                [(_s(p, "bondName"), _s(p, "bondMode")) for p in bonds],
            ),
        ),
        (
            "Accelerators",
            _table(
                ("Kind", "PCI address", "Model", "Memory", "Serial"),
                [
                    (
                        _s(p, "acceleratorKind"),
                        _s(p, "pciAddress"),
                        _s(p, "model"),
                        _gib(p["capacityBytes"]) if "capacityBytes" in p else "-",
                        _s(p, "serialNumber"),
                    )
                    for p in accel
                ],
            ),
        ),
        (
            "Management controller",
            _table(
                ("Controller", "Address", "Firmware", "Model"),
                [
                    (
                        _s(p, "controllerId"),
                        _s(p, "managementAddress"),
                        _s(p, "firmwareVersion"),
                        _s(p, "model"),
                    )
                    for p in mgmt
                ],
            ),
        ),
        (
            "Observed by",
            _table(
                ("Connector", "Probe", "Tool", "Digest", "Observed at"),
                [
                    (
                        _s(p, "connector"),
                        _s(p, "probeKind"),
                        _s(p, "tool"),
                        _s(p, "probeDigest"),
                        _s(p, "observedAt"),
                    )
                    for p in seen
                ],
            ),
        ),
        (
            "Lifecycle history",
            _table(
                ("Observed at", "Edge", "From", "To", "Event"),
                [
                    (
                        _s(p, "observedAt"),
                        _s(p, "appliedEdgeId"),
                        _s(p, "previousState"),
                        _s(p, "nextState"),
                        _s(p, "firedByEvent"),
                    )
                    for p in history
                ],
            ),
        ),
    ]


def render_machine_markdown(facts: MachineFacts) -> str:
    """The description of one machine as Markdown with LF newlines."""
    machine = facts.machine
    memory = machine.get("memoryTotalBytes")
    summary = (
        ("Machine", facts.iri),
        ("Lifecycle", _s(machine, "machineLifecycleState")),
        ("Identity", _s(machine, "identityTier")),
        ("Roles", _s(machine, "machineRole")),
        ("Groups", _s(machine, "machineGroup")),
        ("Addresses", _s(machine, "machineAddress")),
        ("Management address", _s(machine, "managementAddress")),
        ("Operating system", _s(machine, "operatingSystem")),
        ("Architecture", _s(machine, "architecture")),
        ("Memory", _gib(memory) if memory is not None else "-"),
    )
    lines = [
        f"# {_text(machine.get('machineName'))}",
        "",
        "| Field | Value |",
        "|---|---|",
    ]
    lines.extend(f"| {name} | {_text(value)} |" for name, value in summary)
    for heading, body in _sections(facts):
        lines.extend(["", f"## {heading}", "", *body])
    return "\n".join(line.rstrip() for line in lines) + "\n"


def machine_query(machine: str) -> str:
    """``MACHINE_FACTS_QUERY`` for one validated host name or machine IRI."""
    if re.fullmatch(_IRI_PATTERN[1:-1], machine):
        selector = f"FILTER(?m = <{machine}>)"
    elif re.fullmatch(_HOST_PATTERN[1:-1], machine):
        selector = f'?m core:machineName "{machine}"'
    else:
        raise ValueError("machine is neither a host name nor a machine IRI")
    return MACHINE_FACTS_QUERY.format(selector=selector)


def term_value(term: Any) -> Any:
    """A SPARQL result term as plain data: IRIs lose their brackets, literals their type."""
    if not isinstance(term, str):
        return term
    if term.startswith("<") and term.endswith(">"):
        return term[1:-1]
    if term.startswith('"'):
        end = term.rfind('"')
        return term[1:end] if end > 0 else term
    return term


__all__ = [
    "MACHINE_FACTS_QUERY",
    "MACHINE_PATTERN",
    "NONE_RECORDED",
    "MachineFacts",
    "facts_from_rows",
    "machine_query",
    "render_machine_markdown",
    "term_value",
]
