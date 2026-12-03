"""The sandbox scenario driver (ARBORA-DEPLOY-R019.9).

``arbora-sandbox drive <scenario>`` replays one scenario document of the
arbora-city format (``CITY-SOURCE-R011.1``) on a running sandbox. Each step
fires at its ``at_s`` on the driver's own clock and reaches the city only
through a real producer: an Arbora operation called through the sandbox's MCP
door, or a call on the fixture connector that serves the step's role. The
producer route table ``PRODUCER_ROUTES`` is the one authority for which
producer a stream has. The driver edits no response and mocks no identity;
the sandbox runs in the explicit no-auth mode, so every call is the sandbox
principal's own.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from arbora.deployment.acceptance.runner import err, ok, unwrap

__all__ = [
    "PRODUCER_ROUTES",
    "STREAMS",
    "Call",
    "DoorRefusal",
    "LoopbackDoor",
    "ProducerRoute",
    "Scenario",
    "ScenarioRefusal",
    "city_package_file",
    "drive",
    "load_scenario",
    "parse_scenario",
    "plan",
]

#: The streams of the scenario format, in the order of ``CITY-SOURCE-R011.1``.
STREAMS = (
    "events.list",
    "fleet.city.activity",
    "runs.events",
    "fleet.status",
    "inventory.machines.list",
    "work.items.list",
    "ingest.jobs.list",
    "a2a.peer.list",
    "evolution.proposals.list",
    "fleet.city.presence",
)
_SECRET_KEYS = frozenset(
    {"token", "secret", "password", "authorization", "cookie", "api_key"}
)
_DOCUMENT_KEYS = frozenset({"version", "id", "title", "seed", "duration_s", "steps"})
_STEP_KEYS = frozenset({"at_s", "stream", "entry"})
_ID = re.compile(r"[a-z0-9-]{1,48}")
_MAX_STEPS = 2000
#: The tool of ``SCION-CONNECTOR-CONTROL-R931.1`` that serves a connector's timed events.
FIXTURE_EVENTS_TOOL = "fixture_events"


class ScenarioRefusal(ValueError):
    """``SCENARIO_INVALID`` (with the JSON path), ``SCENARIO_ROLE_ABSENT`` or ``SCENARIO_NOT_FOUND``."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


class DoorRefusal(RuntimeError):
    """An Arbora operation refused or failed; ``SANDBOX_PRODUCER_UNAVAILABLE`` before a run."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def _invalid(path: str, reason: str) -> ScenarioRefusal:
    return ScenarioRefusal("SCENARIO_INVALID", f"{path}: {reason}")


@dataclass(frozen=True, slots=True)
class Step:
    at_s: float
    stream: str
    entry: Mapping[str, Any]

    @property
    def role(self) -> str | None:
        subject = self.entry.get("subject")
        return str(subject["role"]) if isinstance(subject, dict) else None


@dataclass(frozen=True, slots=True)
class Scenario:
    id: str
    title: str
    duration_s: float
    steps: tuple[Step, ...]


def _secret_free(value: Any, path: str) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in _SECRET_KEYS:
                raise _invalid(f"{path}.{key}", "secret-named key")
            _secret_free(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _secret_free(item, f"{path}[{index}]")


def _number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _require(holds: bool, path: str, reason: str) -> None:
    if not holds:
        raise _invalid(path, reason)


def _closed(raw: Mapping[str, Any], allowed: frozenset[str], path: str) -> None:
    unknown = sorted(set(raw) - allowed)
    _require(not unknown, f"{path}.{unknown[0] if unknown else ''}", "unknown key")


def _within(value: Any, low: float, high: float) -> bool:
    return _number(value) and low <= value <= high


def _header(document: Any) -> tuple[str, str, float, list[Any]]:
    _require(isinstance(document, dict), "$", "a scenario is an object")
    _closed(document, _DOCUMENT_KEYS, "$")
    _require(document.get("version") == 1, "$.version", "version must be 1")
    ident, title = document.get("id"), document.get("title")
    _require(
        isinstance(ident, str) and bool(_ID.fullmatch(ident)),
        "$.id",
        "id must match [a-z0-9-]{1,48}",
    )
    _require(
        isinstance(title, str) and len(title) <= 80,
        "$.title",
        "title has at most 80 characters",
    )
    duration = document.get("duration_s")
    _require(_within(duration, 1, 3600), "$.duration_s", "duration_s is 1 to 3600")
    steps = document.get("steps")
    _require(isinstance(steps, list), "$.steps", "steps is a list")
    _require(len(steps) <= _MAX_STEPS, f"$.steps[{_MAX_STEPS}]", "at most 2000 steps")
    return str(ident), str(title), float(duration), list(steps)


def _timing(at_s: Any, path: str, previous: float, duration: float) -> None:
    _require(_within(at_s, 0, duration), path, "at_s runs from 0 to duration_s")
    on_grid = math.isclose(at_s * 20, round(at_s * 20), abs_tol=1e-6)
    _require(on_grid, path, "at_s moves in steps of 0.05")
    _require(at_s >= previous, path, "steps are not in at_s order")


def _entry(entry: Any, path: str, roles: frozenset[str]) -> None:
    _require(isinstance(entry, dict), path, "an entry is an object")
    for key in ("seq", "at"):
        _require(key not in entry, f"{path}.{key}", "the driver sets seq and at")
    subject = entry.get("subject")
    if subject is None:
        return
    shaped = isinstance(subject, dict) and set(subject) == {"role"}
    _require(shaped, f"{path}.subject", "a subject is { role }")
    _require(
        subject["role"] in roles, f"{path}.subject.role", "role outside the catalog"
    )


def _step(
    raw: Any, path: str, previous: float, duration: float, roles: frozenset[str]
) -> Step:
    _require(isinstance(raw, dict), path, "a step is an object")
    _closed(raw, _STEP_KEYS, path)
    _timing(raw.get("at_s"), f"{path}.at_s", previous, duration)
    _require(raw.get("stream") in STREAMS, f"{path}.stream", "unknown stream")
    _entry(raw.get("entry"), f"{path}.entry", roles)
    return Step(at_s=float(raw["at_s"]), stream=str(raw["stream"]), entry=raw["entry"])


def parse_scenario(document: Any, roles: Sequence[str]) -> Scenario:
    """Validate one scenario document; the first fault refuses with its JSON path."""
    ident, title, duration, steps = _header(document)
    _secret_free(document, "$")
    known = frozenset(roles)
    parsed: list[Step] = []
    previous = 0.0
    for index, raw in enumerate(steps):
        step = _step(raw, f"$.steps[{index}]", previous, duration, known)
        previous = step.at_s
        parsed.append(step)
    return Scenario(id=ident, title=title, duration_s=duration, steps=tuple(parsed))


def city_package_file(package: Path, export: str) -> Path:
    """The file one ``exports`` entry of the arbora-city ``package.json`` names.

    A pattern export such as ``./scenarios/*`` takes the part after the prefix.
    """
    document = json.loads((package / "package.json").read_text(encoding="utf-8"))
    exports: Mapping[str, Any] = document.get("exports") or {}
    target = exports.get(export)
    if isinstance(target, str):
        return package / target
    for pattern, mapped in exports.items():
        prefix = pattern.removesuffix("*")
        if (
            pattern.endswith("*")
            and export.startswith(prefix)
            and isinstance(mapped, str)
        ):
            return package / mapped.replace("*", export.removeprefix(prefix))
    raise ScenarioRefusal("SCENARIO_NOT_FOUND", f"the city package exports no {export}")


def load_scenario(reference: str, package: Path | None) -> Any:
    """Read a scenario by file path, or by bundled id from the arbora-city package."""
    path = Path(reference)
    if not path.is_file():
        if package is None or not _ID.fullmatch(reference):
            raise ScenarioRefusal("SCENARIO_NOT_FOUND", f"no scenario {reference!r}")
        path = city_package_file(package, f"./scenarios/{reference}.json")
        if not path.is_file():
            raise ScenarioRefusal(
                "SCENARIO_NOT_FOUND", f"no bundled scenario {reference!r}"
            )
    return json.loads(path.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- routes

#: Sends one intent-tool call through the sandbox door: (verb, op, params) -> the value.
Door = Callable[[str, str, Mapping[str, Any]], Any]
#: Builds one call's params from the step entry, its role's server and the door.
Builder = Callable[[Mapping[str, Any], str | None, Door], dict[str, Any]]


@dataclass(frozen=True, slots=True)
class ProducerRoute:
    """The one real producer of a stream: the row that owns it and the call that reaches it."""

    stream: str
    producer: str
    verb: str
    op: str
    build: Builder
    #: The ``kind`` values of an observer entry this route produces; empty means any.
    kinds: frozenset[str] = frozenset()


def _connector_call(tool: str | None) -> Builder:
    def build(
        entry: Mapping[str, Any], server: str | None, _door: Door
    ) -> dict[str, Any]:
        name = tool or str(entry.get("tool") or "")
        arguments = entry.get("arguments") if tool is None else {}
        return {"server": server, "tool": name, "arguments": dict(arguments or {})}

    return build


def _alert(entry: Mapping[str, Any], server: str | None, _door: Door) -> dict[str, Any]:
    attrs = entry.get("attrs") or {}
    status = "resolved" if entry.get("state") == "resolved" else "firing"
    labels = {
        "alertname": str(attrs.get("name") or "scenario"),
        "severity": str(attrs.get("severity") or "warning"),
        "instance": str(server or ""),
    }
    return {"status": status, "alerts": [{"status": status, "labels": labels}]}


def _heartbeat(
    entry: Mapping[str, Any], _server: str | None, door: Door
) -> dict[str, Any]:
    snapshot = door("ask", "fleet.city.presence", {})
    revision = int(snapshot.get("revision", 0)) if isinstance(snapshot, dict) else 0
    return {
        "expected_revision": revision,
        "x": float(entry.get("x", 0.0)),
        "y": float(entry.get("y", 0.0)),
        "heading": float(entry.get("heading", 0.0)),
    }


def _decide(
    entry: Mapping[str, Any], _server: str | None, _door: Door
) -> dict[str, Any]:
    vetoed = entry.get("state") in {"vetoed", "retired"}
    return {
        "proposal_id": str(entry.get("id") or ""),
        "decision": "veto" if vetoed else "approve",
        "proposal_digest": str(entry.get("digest") or ""),
        "reason": str(entry.get("title") or "scenario step")[:1024],
    }


def _observe(
    _entry: Mapping[str, Any], server: str | None, _door: Door
) -> dict[str, Any]:
    return {"source_id": str(server or ""), "mode": "incremental"}


_FIXTURE_EVENTS = _connector_call(FIXTURE_EVENTS_TOOL)
_FIXTURE_STREAMS = (
    "runs.events",
    "fleet.status",
    "work.items.list",
    "ingest.jobs.list",
    "a2a.peer.list",
)
_CONNECTOR_ROW = "SCION-CONNECTOR-CONTROL-R931.1"

#: Each stream's one real producer (ARBORA-DEPLOY-R019.9).
PRODUCER_ROUTES: Mapping[str, ProducerRoute] = MappingProxyType(
    {
        "events.list": ProducerRoute(
            "events.list",
            "ARBORA-OPS-R960",
            "act",
            "messaging.alert",
            _alert,
            kinds=frozenset({"alert"}),
        ),
        "fleet.city.presence": ProducerRoute(
            "fleet.city.presence",
            "ARBORA-OPS-R915.2",
            "write",
            "fleet.city.presence.heartbeat",
            _heartbeat,
        ),
        "evolution.proposals.list": ProducerRoute(
            "evolution.proposals.list",
            "ARBORA-OPS-R962",
            "act",
            "evolution.proposals.decide",
            _decide,
        ),
        "inventory.machines.list": ProducerRoute(
            "inventory.machines.list",
            "ARBORA-OPS-R961",
            "act",
            "ingest.sources.sync",
            _observe,
        ),
        "fleet.city.activity": ProducerRoute(
            "fleet.city.activity",
            "ARBORA-DEPLOY-R019.8",
            "act",
            "fleet.call",
            _connector_call(None),
        ),
        **{
            stream: ProducerRoute(
                stream, _CONNECTOR_ROW, "act", "fleet.call", _FIXTURE_EVENTS
            )
            for stream in _FIXTURE_STREAMS
        },
    }
)


@dataclass(frozen=True, slots=True)
class Call:
    """One planned step: when it fires, its route and the server its role resolves to."""

    at_s: float
    route: ProducerRoute
    entry: Mapping[str, Any]
    server: str | None


def _call(step: Step, servers: Mapping[str, str]) -> Call:
    """The planned call of one step, or the refusal that names why it has none."""
    route = PRODUCER_ROUTES[step.stream]
    kind = step.entry.get("kind")
    if route.kinds and kind not in route.kinds:
        raise DoorRefusal(
            "SANDBOX_PRODUCER_UNAVAILABLE",
            f"{step.stream} kind {kind!r} has no served producer ({route.producer})",
        )
    server = servers.get(step.role or "")
    if route.op == "fleet.call" and server is None:
        raise ScenarioRefusal(
            "SCENARIO_ROLE_ABSENT",
            f"the {step.stream} step at {step.at_s}s names no role",
        )
    return Call(step.at_s, route, step.entry, server)


def _served(op: str, door: Door) -> None:
    try:
        door("find", op, {})
    except DoorRefusal as refusal:
        raise DoorRefusal(
            "SANDBOX_PRODUCER_UNAVAILABLE", f"{op} is not served: {refusal}"
        ) from refusal


def plan(
    scenario: Scenario, servers: Mapping[str, str], door: Door
) -> tuple[Call, ...]:
    """Resolve every role and producer before the run moves to ``driving``.

    A role the running fleet does not serve refuses ``SCENARIO_ROLE_ABSENT``.
    A producer that this Arbora does not serve, or an observer kind no served
    producer emits, refuses ``SANDBOX_PRODUCER_UNAVAILABLE`` naming it.
    """
    roles = {s.role for s in scenario.steps if s.role}
    absent = sorted(roles - set(servers))
    if absent:
        raise ScenarioRefusal("SCENARIO_ROLE_ABSENT", ", ".join(absent))
    calls = tuple(_call(step, servers) for step in scenario.steps)
    for op in sorted({call.route.op for call in calls}):
        _served(op, door)
    return calls


def drive(
    calls: Sequence[Call],
    door: Door,
    *,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    """Fire each planned call at its ``at_s`` on the driver's clock; one report line per step."""
    start = clock()
    report: list[dict[str, Any]] = []
    for call in calls:
        delay = call.at_s - (clock() - start)
        if delay > 0:
            sleep(delay)
        params = call.route.build(call.entry, call.server, door)
        door(call.route.verb, call.route.op, params)
        report.append(
            {"at_s": call.at_s, "stream": call.route.stream, "op": call.route.op}
        )
    return report


# --------------------------------------------------------------------------- the door


def _plan_ref(value: Any) -> str | None:
    if isinstance(value, dict):
        ref = value.get("plan_ref")
        if isinstance(ref, str) and ref:
            return ref
        return next((r for v in value.values() if (r := _plan_ref(v))), None)
    return None


def _envelope(result: Any) -> dict[str, Any]:
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        return structured
    for content in getattr(result, "content", None) or ():
        text = getattr(content, "text", None)
        if text is not None:
            try:
                parsed = json.loads(text)
            except ValueError:
                return {
                    "ok": False,
                    "error": {"code": "non-json", "message": text[:200]},
                }
            return (
                parsed if isinstance(parsed, dict) else {"ok": True, "result": parsed}
            )
    return {"ok": False, "error": {"code": "empty", "message": "no content"}}


class LoopbackDoor:
    """The sandbox's own MCP door on loopback: one intent-tool call per operation.

    A ``write``, ``act`` or ``manage`` call previews first and executes by
    resubmitting the returned ``plan_ref``, the same contract every caller has.
    """

    def __init__(self, mcp_url: str, timeout: float = 30.0) -> None:
        self.mcp_url = mcp_url
        self.timeout = timeout

    def __call__(self, verb: str, op: str, params: Mapping[str, Any]) -> Any:
        return asyncio.run(self._call(verb, op, dict(params)))

    async def _call(self, verb: str, op: str, params: dict[str, Any]) -> Any:
        from fastmcp import Client

        # release-gate: not a connector; the sandbox driver reaches arbora's own door
        async with Client(self.mcp_url, timeout=self.timeout) as client:

            async def send(arguments: dict[str, Any]) -> dict[str, Any]:
                result = await client.call_tool(verb, arguments, raise_on_error=False)
                return _envelope(result)

            envelope = await send({"op": op, "params": params})
            ref = _plan_ref(envelope) if verb in {"write", "act", "manage"} else None
            if ref is not None:
                envelope = await send(
                    {"op": op, "params": {**params, "plan_ref": ref}, "execute": True}
                )
        if not ok(envelope):
            raise DoorRefusal("OPERATION_REFUSED", f"{op}: {err(envelope)}")
        return unwrap(envelope)
