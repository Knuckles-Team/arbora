"""Startup bindings that connect the served host to its ports.

The composition root calls these once while it builds the server:

* :func:`bind_messaging_ports` binds the messaging host ports. No turn
  handler is bound, so no channel message starts an agent. The action gate is the Arbora
  admission decision for one outbound send, the outbound mirror records a sent
  message in the knowledge engine, and the runtime signal goes to the bounded
  signal buffer.
* :func:`bind_health_probes` binds the readiness probes for the engine and for
  fleet supervision.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from arbora.observability.state import HealthState, RuntimeSignalBuffer
from arbora.unique_records import create_record, has_record_writer

__all__ = [
    "SendDecision",
    "action_gate",
    "bind_health_probes",
    "bind_messaging_ports",
    "outbound_mirror",
    "prompt_normalizer",
]

#: The scopes that admit an outbound message send; each is an engine scope.
SEND_SCOPES = frozenset({"kg:write", "kg:admin"})


class HostTools(Protocol):
    """What the host bindings read of the host tool table: its read-only intent verbs."""

    @property
    def verbs(self) -> Mapping[str, Any]: ...


@dataclass(frozen=True, slots=True)
class SendDecision:
    """The admission decision for one outbound send."""

    allowed: bool
    decision: str
    reason: str


def _current_session() -> Any:
    from arbora.security.session import current_session

    return current_session()


def action_gate(request: Mapping[str, str], engine: Any) -> SendDecision:
    """Admit an outbound send only for a verified session with a send scope."""
    del engine
    session = _current_session()
    scopes = frozenset(getattr(session, "scopes", ()) or ())
    if session is None:
        return SendDecision(False, "deny", "no verified session")
    if scopes & SEND_SCOPES:
        return SendDecision(True, "allow", f"{request.get('kind', 'send')} admitted")
    return SendDecision(False, "deny", "the session holds no send scope")


async def outbound_mirror(message: Any, engine: Any) -> None:
    """Record one sent message as an ``OutboundMessage`` node in the engine."""
    if not has_record_writer(engine):
        return
    platform = str(getattr(message, "platform", ""))
    channel = str(getattr(message, "channel_id", ""))
    content = str(getattr(message, "content", ""))
    digest = hashlib.sha256(
        f"{platform}\x00{channel}\x00{content}".encode()
    ).hexdigest()
    await asyncio.to_thread(
        create_record,
        engine,
        f"outbound:{digest[:32]}",
        "OutboundMessage",
        {
            "platform": platform,
            "channel_id": channel,
            "text": content,
            "sent_at": time.time(),
        },
    )


def prompt_normalizer(
    engine_provider: Callable[[], Any], verbs: Mapping[str, Any]
) -> Any:
    """The process modality seam, recording provenance in the served engine.

    ARBORA-OPS-R899: audio parts go to the fleet's speech-to-text capability
    through the governed ``find``/``act`` verbs; each kept original and its
    transcript link are written as ``MediaAttachment``/``Transcript`` records.
    """
    from arbora.modality import default_normalizer
    from arbora.modality.fleet_port import NativeIntentFleet
    from arbora.modality.provenance import engine_recorder

    return default_normalizer(
        fleet=NativeIntentFleet(verbs), recorder=engine_recorder(engine_provider)
    )


def bind_messaging_ports(
    engine_provider: Callable[[], Any],
    tools: HostTools,
    signals: RuntimeSignalBuffer,
    delegation: Mapping[str, Any],
) -> None:
    """Bind the messaging host ports at startup; no agent runs from a channel."""
    from arbora.messaging.host_ports import bind_host_ports
    from arbora.observability.runtime_signals import record_runtime_signal

    def runtime_signal(kind: str, subject: str, detail: Mapping[str, Any]) -> None:
        record_runtime_signal(signals, kind, subject, dict(detail))

    bind_host_ports(
        action_gate=action_gate,
        outbound_mirror=outbound_mirror,
        runtime_signal=runtime_signal,
        prompt_normalizer=prompt_normalizer(engine_provider, tools.verbs),
        delegation=delegation,
    )


#: The engine's Cypher dialect requires a MATCH clause: a bare ``RETURN 1`` is
#: refused (INVALID_ARGUMENT), which held every served pod's readiness at 503.
ENGINE_PROBE_QUERY = "MATCH (n) RETURN n LIMIT 1"


def _engine_probe(
    engine_provider: Callable[[], Any],
) -> Callable[[Any], dict[str, Any]]:
    """The readiness probe of the host's engine, one query under the session."""

    def probe(session: Any) -> dict[str, Any]:
        engine = engine_provider()
        if engine is None:
            return {"status": "unhealthy", "reason": "no engine is bound"}
        from arbora.security.session import use_session

        if session is None:
            engine.query_cypher(ENGINE_PROBE_QUERY, {})
        else:
            with use_session(session):
                engine.query_cypher(ENGINE_PROBE_QUERY, {})
        return {"status": "ok"}

    return probe


def _fleet_probe(gateway: Any) -> Callable[[Any], dict[str, Any]]:
    """The fleet supervision probe over the health the gateway field holds."""

    def probe(session: Any) -> dict[str, Any]:
        return _fleet_health(gateway, session)

    return probe


def _fleet_health(gateway: Any, session: Any) -> dict[str, Any]:
    from arbora.gateway import fleet as fleet_api
    from arbora.security.session import use_session

    def _collect() -> Any:
        return fleet_api.collect_health(gateway)

    if session is None:
        snapshot = _collect()
    else:
        with use_session(session):
            snapshot = _collect()
    detail = snapshot.evidence.model_dump(mode="json")
    if snapshot.evidence.ready:
        return {"status": "ok", "detail": detail}
    return {
        "status": "unhealthy",
        "reason": f"fleet supervisory evidence is {snapshot.evidence.status}",
        "detail": detail,
    }


def bind_health_probes(
    health: HealthState, engine_provider: Callable[[], Any], gateway: Any
) -> None:
    """Bind the mandatory readiness probes, source provenance and the code step."""
    from arbora.deployment.live_mount_guard import source_provenance_probe
    from arbora.execution.code_step_probe import CodeStepCapability

    health.probes.bind("engine", _engine_probe(engine_provider))
    health.probes.bind("source_provenance", source_provenance_probe)
    health.probes.bind("fleet_supervision", _fleet_probe(gateway))
    health.probes.bind("code_step", CodeStepCapability().check)
