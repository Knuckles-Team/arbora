"""Pure Markdown description of one machine from graph rows (ARBORA-OPS-R959.9).

``facts_from_rows`` folds the ``?s ?p ?o`` rows of one machine, its parts, its
observers and its transition records into ``MachineFacts``.
``render_machine_markdown`` is a pure function of those facts: it reads no
clock, no environment and no network. Tables sort by natural key, a byte count
prints in GiB by integer arithmetic, newlines are LF and the text ends with one
LF.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

NONE_RECORDED = "None recorded."
CORE_NAMESPACE = "https://knuckles-team.github.io/ontology/core#"
_HOST_PATTERN = r"^[a-z0-9][a-z0-9-]{0,62}$"
_IRI_PATTERN = r"^urn:machine:(uuid|serial|bmc|host):[0-9a-f]{32}$"
#: The machine IRI shape, public for the ``after`` cursor of ``inventory.machines.list``.
MACHINE_IRI_PATTERN = _IRI_PATTERN
#: A validated host name or machine IRI; anything else is refused before a query.
MACHINE_PATTERN = f"(?:{_HOST_PATTERN[1:-1]})|(?:{_IRI_PATTERN[1:-1]})"

_PART_RELATIONS = (
    "hasProcessor",
    "hasMemoryModule",
    "hasStorageDevice",
    "hasNetworkInterface",
    "hasNetworkBond",
    "hasAccelerator",
    "hasManagementController",
)


def related_subjects(*inverse: str) -> str:
    """The pattern that binds ``?s`` to the machine ``?m``, its parts and its records.

    ``inverse`` names the relations that point at the machine. Each arm is one small
    match, so the read of all triples stands once, after it, and is joined on ``?s``.
    """
    arms = [
        "{ ?m core:identityTier ?own . BIND(?m AS ?s) }",
        *(f"{{ ?m core:{relation} ?s }}" for relation in _PART_RELATIONS),
        *(f"{{ ?s core:{relation} ?m }}" for relation in inverse),
    ]
    return "{ " + "\n    UNION ".join(arms) + " }"


#: The one fixed query: the canonical machine, its parts, its observers and its
#: transition records. ``{selector}`` is replaced by a validated fragment only.
MACHINE_FACTS_QUERY = (
    f"PREFIX core: <{CORE_NAMESPACE}>\n"
    "SELECT ?s ?p ?o WHERE {{\n"
    "  {{ SELECT ?m WHERE {{ ?m core:identityTier ?tier . {selector} }} }}\n"
    "  "
    + related_subjects("observes", "transitionOf").replace("{", "{{").replace("}", "}}")
    + "\n"
    "  {{ ?s ?p ?o }}\n"
    "}}"
)
_GIB = 1073741824

#: The part group each core class prints under.
_GROUP_OF_CLASS = MappingProxyType(
    {
        "CentralProcessor": "processors",
        "MemoryModule": "memory_modules",
        "StorageDevice": "storage_devices",
        "NetworkInterface": "network_interfaces",
        "NetworkBond": "network_bonds",
        "Accelerator": "accelerators",
        "ManagementController": "controllers",
        "ProbeSnapshot": "observers",
        "MachineLifecycleTransitionRecord": "transitions",
    }
)

_LIST_PROPERTIES = frozenset(
    {"machineAddress", "machineRole", "machineGroup", "bondMember"}
)


@dataclass(frozen=True)
class MachineFacts:
    """Everything the description prints: plain, sorted-at-render dictionaries."""

    machine: Mapping[str, Any]
    processors: tuple[Mapping[str, Any], ...] = ()
    memory_modules: tuple[Mapping[str, Any], ...] = ()
    storage_devices: tuple[Mapping[str, Any], ...] = ()
    network_interfaces: tuple[Mapping[str, Any], ...] = ()
    network_bonds: tuple[Mapping[str, Any], ...] = ()
    accelerators: tuple[Mapping[str, Any], ...] = ()
    controllers: tuple[Mapping[str, Any], ...] = ()
    observers: tuple[Mapping[str, Any], ...] = ()
    transitions: tuple[Mapping[str, Any], ...] = ()
    iri: str = ""


def _local(term: Any) -> str:
    """The local name of an IRI or a prefixed name; any other value as text."""
    text = str(term)
    for separator in ("#", "/", ":"):
        if separator in text:
            text = text.rsplit(separator, 1)[1]
    return text


def _value(raw: Any) -> Any:
    """A literal as the plain value a row carries (``{"value": ...}`` unwrapped)."""
    if isinstance(raw, Mapping) and "value" in raw:
        return raw["value"]
    return raw


def _triple(row: Any) -> tuple[str, str, Any]:
    if isinstance(row, Mapping):
        return str(_value(row["s"])), str(_value(row["p"])), _value(row["o"])
    subject, predicate, obj = row
    return str(_value(subject)), str(_value(predicate)), _value(obj)


def _fold_rows(
    rows: Iterable[Any],
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """Each subject's properties and each subject's class, from the raw rows."""
    by_subject: dict[str, dict[str, Any]] = defaultdict(dict)
    types: dict[str, str] = {}
    for row in rows:
        subject, predicate, obj = _triple(row)
        name = _local(predicate)
        if name == "type":
            types[subject] = _local(obj)
        elif name in _LIST_PROPERTIES:
            by_subject[subject].setdefault(name, []).append(obj)
        else:
            by_subject[subject][name] = obj
    return by_subject, types


def _canonical_machine(
    by_subject: Mapping[str, Mapping[str, Any]], types: Mapping[str, str]
) -> str:
    """The one subject typed ``Machine`` that carries ``identityTier``."""
    machines = [
        subject
        for subject, kind in types.items()
        if kind == "Machine" and "identityTier" in by_subject[subject]
    ]
    if len(machines) != 1:
        raise ValueError("rows must describe exactly one canonical machine")
    return machines[0]


def _part_record(
    subject: str,
    by_subject: Mapping[str, Mapping[str, Any]],
    names: Mapping[str, str],
) -> dict[str, Any]:
    """One part's properties, its bond members named by interface."""
    record = dict(by_subject[subject])
    members = record.get("bondMember", ())
    if members:
        record["bondMember"] = [
            names.get(str(member), str(member)) for member in members
        ]
    return record


def facts_from_rows(rows: Iterable[Any]) -> MachineFacts:
    """Fold ``?s ?p ?o`` rows into the facts of one machine.

    The canonical machine is the subject typed ``Machine`` that carries
    ``identityTier``. Each part, observer and transition is a subject of its
    class. A row about no known subject is ignored.
    """
    by_subject, types = _fold_rows(rows)
    machine = _canonical_machine(by_subject, types)
    names = {
        subject: str(
            by_subject[subject].get("interfaceName")
            or by_subject[subject].get("deviceName")
            or subject
        )
        for subject in types
    }
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for subject, kind in types.items():
        group = _GROUP_OF_CLASS.get(kind)
        if group is not None:
            groups[group].append(_part_record(subject, by_subject, names))
    return MachineFacts(
        machine=by_subject[machine],
        iri=machine,
        **{group: tuple(items) for group, items in groups.items()},
    )


def _text(value: Any) -> str:
    """One table cell: empty for a missing value, no pipe or newline."""
    if value is None or value == "":
        return ""
    return str(value).replace("|", "\\|").replace("\n", " ").replace("\r", "")


def _gib(value: Any) -> str:
    """A byte count in GiB with one decimal, by integer arithmetic only."""
    if value is None or value == "":
        return ""
    tenths = int(value) * 10 // _GIB
    return f"{tenths // 10}.{tenths % 10} GiB"


def _list(value: Any) -> str:
    items = value if isinstance(value, list) else [] if value is None else [value]
    return ", ".join(sorted(_text(item) for item in items))


def _int_key(value: Any) -> tuple[int, int, str]:
    """Numbers sort numerically before text; both sort by code point."""
    text = str(value) if value is not None else ""
    return (0, int(text), "") if text.isdigit() else (1, 0, text)


def _sorted(items: Sequence[Mapping[str, Any]], *keys: str) -> list[Mapping[str, Any]]:
    def key(item: Mapping[str, Any]) -> tuple[Any, ...]:
        return tuple(_int_key(item.get(name)) for name in keys)

    return sorted(items, key=key)


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    lines = [
        "| " + " | ".join(headers) + " |",
        "|" + "|".join("---" for _ in headers) + "|",
    ]
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    return lines


def _section(
    title: str,
    items: Sequence[Mapping[str, Any]],
    keys: Sequence[str],
    columns: Sequence[tuple[str, Callable[[Mapping[str, Any]], str]]],
) -> list[str]:
    lines = ["", f"## {title}", ""]
    if not items:
        return [*lines, NONE_RECORDED]
    rows = [[cell(item) for _, cell in columns] for item in _sorted(items, *keys)]
    return [*lines, *_table([name for name, _ in columns], rows)]


def _get(name: str) -> Callable[[Mapping[str, Any]], str]:
    return lambda item: _text(item.get(name))


def _size(name: str) -> Callable[[Mapping[str, Any]], str]:
    return lambda item: _gib(item.get(name))


def _members(item: Mapping[str, Any]) -> str:
    return _list(item.get("bondMember"))


def render_machine_markdown(facts: MachineFacts) -> str:
    """The Markdown description: header, summary table, nine part sections."""
    machine = facts.machine
    summary = [
        ("Machine", _text(machine.get("machineName"))),
        ("Lifecycle", _text(machine.get("machineLifecycleState"))),
        ("Identity", _text(machine.get("identityTier"))),
        ("Roles", _list(machine.get("machineRole"))),
        ("Groups", _list(machine.get("machineGroup"))),
        ("Addresses", _list(machine.get("machineAddress"))),
        ("Management address", _text(machine.get("managementAddress"))),
        ("Operating system", _text(machine.get("operatingSystem"))),
        ("Architecture", _text(machine.get("architecture"))),
        ("Memory", _gib(machine.get("memoryTotalBytes"))),
    ]
    lines = [f"# {_text(machine.get('machineName'))}", ""]
    lines += _table(["Field", "Value"], [[name, value] for name, value in summary])
    lines += _section(
        "Processors",
        facts.processors,
        ("socketIndex",),
        [
            ("Socket", _get("socketIndex")),
            ("Model", _get("model")),
            ("Cores", _get("coreCount")),
            ("Threads", _get("threadCount")),
        ],
    )
    lines += _section(
        "Memory modules",
        facts.memory_modules,
        ("componentSlot",),
        [
            ("Slot", _get("componentSlot")),
            ("Size", _size("capacityBytes")),
            ("Serial", _get("serialNumber")),
            ("Model", _get("model")),
        ],
    )
    lines += _section(
        "Storage devices",
        facts.storage_devices,
        ("deviceName",),
        [
            ("Device", _get("deviceName")),
            ("Model", _get("model")),
            ("Serial", _get("serialNumber")),
            ("Size", _size("capacityBytes")),
            ("Medium", _get("storageMedium")),
        ],
    )
    lines += _section(
        "Network interfaces",
        facts.network_interfaces,
        ("interfaceName",),
        [
            ("Interface", _get("interfaceName")),
            ("MAC", _get("macAddress")),
            ("Speed (Mb/s)", _get("speedMegabits")),
            ("Link", _get("linkState")),
        ],
    )
    lines += _section(
        "Network bonds",
        facts.network_bonds,
        ("bondName",),
        [
            ("Bond", _get("bondName")),
            ("Mode", _get("bondMode")),
            ("Members", _members),
        ],
    )
    lines += _section(
        "Accelerators",
        facts.accelerators,
        ("acceleratorKind", "pciAddress"),
        [
            ("Kind", _get("acceleratorKind")),
            ("Model", _get("model")),
            ("Memory", _size("capacityBytes")),
            ("PCI address", _get("pciAddress")),
            ("Serial", _get("serialNumber")),
        ],
    )
    lines += _section(
        "Management controller",
        facts.controllers,
        ("controllerId",),
        [
            ("Controller", _get("controllerId")),
            ("Address", _get("managementAddress")),
            ("Firmware", _get("firmwareVersion")),
            ("Model", _get("model")),
        ],
    )
    lines += _section(
        "Observed by",
        facts.observers,
        ("connector", "probeKind"),
        [
            ("Connector", _get("connector")),
            ("Probe", _get("probeKind")),
            ("Tool", _get("tool")),
            ("Digest", _get("probeDigest")),
            ("Observed at", _get("observedAt")),
        ],
    )
    lines += _section(
        "Lifecycle history",
        facts.transitions,
        ("observedAt", "appliedEdgeId"),
        [
            ("Observed at", _get("observedAt")),
            ("From", _get("previousState")),
            ("To", _get("nextState")),
            ("Edge", _get("appliedEdgeId")),
            ("Event", _get("firedByEvent")),
        ],
    )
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
