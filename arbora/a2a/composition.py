"""Composition root for the Arbora A2A facade."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from typing import Any

from arbora.api.domain.a2a.media_refs import SessionMediaRefStore
from arbora.core.settings import RuntimeConfig
from arbora.run_origin import RunOriginRegistry

from .authority import WorkItemA2AAuthority
from .engine_decider import EngineHarnessConfigDecider
from .event_log import A2AEventLog, A2AEventStreams, StreamClock
from .history import EngineTransitionHistory
from .push import PushDeliveryWorker
from .routing import OrchestratorA2ARouter
from .service import A2ACardMetadata, A2AService

__all__ = [
    "build_a2a_service",
    "compose_anonymous_a2a",
]


def _tenant() -> str:
    from arbora.security.session import current_session

    return str(getattr(current_session(), "tenant", ""))


def _principal() -> str:
    from arbora.security.session import current_session

    actor = getattr(current_session(), "actor", None)
    return str(getattr(actor, "actor_id", ""))


def _principal_kind() -> str:
    """The verified caller's principal class: ``human`` or ``service``."""
    from arbora.security.actor_context import ActorType
    from arbora.security.session import current_session

    kind = getattr(getattr(current_session(), "actor", None), "actor_type", None)
    labels: dict[object, str] = {
        ActorType.HUMAN: "human",
        ActorType.AUTOMATED_SERVICE: "service",
    }
    return labels.get(kind, str(kind))


def stream_buffer_events(config: object) -> int:
    """``a2a.stream_buffer_events``: the slow-consumer bound, from 8 to 4096."""
    value = getattr(config, "a2a_stream_buffer_events", 256)
    if type(value) is not int or not 8 <= value <= 4_096:
        raise ValueError("a2a_stream_buffer_events must be an integer from 8 to 4096")
    return value


def _harness_decider(
    decide: Callable[[dict[str, Any]], Any] | None,
    feature_schema: Callable[[str], Mapping[str, Any]] | None,
    principal: Callable[[], str] | None,
) -> EngineHarnessConfigDecider | None:
    """The engine harness decider, present only when a ``Decide`` port is wired."""
    if decide is None:
        return None
    return EngineHarnessConfigDecider(
        decide,
        feature_schema=feature_schema or (lambda tenant: {}),
        principal=principal or _principal,
    )


async def compose_anonymous_a2a(
    client: Any, *, graph: str, policy: Any, config: RuntimeConfig, audit: Any = None
) -> Any:
    """The read-only anonymous ``/a2a`` application, or ``None`` when it must not compose.

    The owner composes only for a client in explicit none mode that reports
    ``GetRunWorkItem`` support (ARBORA-IDENTITY-R004.8.2); the application is mounted
    beside, never in place of, the verified one.
    """
    from .anonymous import AnonymousNoRouter, create_anonymous_a2a_application
    from .anonymous_native import compose_anonymous_task_reads, log_audit

    owner = await compose_anonymous_task_reads(
        client, graph=graph, policy=policy, audit=audit or log_audit
    )
    if owner is None:
        return None
    return create_anonymous_a2a_application(
        owner=owner,
        service=A2AService(authority=owner, router=AnonymousNoRouter(), config=config),
    )


def build_a2a_service(
    *,
    engine_provider: Callable[[], Any],
    origins: RunOriginRegistry,
    card_metadata: A2ACardMetadata | None = None,
    task_plan_config: Any = None,
    hosted_invocation: Any = None,
    clock: StreamClock | None = None,
    decide: Callable[[dict[str, Any]], Any] | None = None,
    feature_schema: Callable[[str], Mapping[str, Any]] | None = None,
    decision_principal: Callable[[], str] | None = None,
    provisioning: Any = None,
    connector_prompt: Any = None,
    capacity: Any = None,
    ports: Any = None,
    executor: Any = None,
    config: RuntimeConfig,
    modality: Any = None,
    identity_broker: Any = None,
) -> A2AService:
    """One service over the WorkItem authority and its durable event cursor.

    The event log is the streaming authority: the card advertises
    ``streaming`` because this function wires it (ARBORA-A2A-R014).
    """
    from .engine_principal import EnginePrincipals
    from .run_delegation import (
        engine_broker_sender,
        engine_delegation_reader,
        engine_process_reader,
        engine_run_delegations,
    )
    from .run_lifecycle import _RUN_LEASE_SECONDS

    log = A2AEventLog(engine_provider, config=config, clock=clock)
    authority = WorkItemA2AAuthority(
        engine_provider,
        # PIN-LAG: None until the installed engine serves agent-run delegations.
        delegations=engine_run_delegations(
            engine_provider,
            clock=time.time,
            lease_s=_RUN_LEASE_SECONDS,
            read=engine_process_reader(engine_provider, identity_broker),
        ),
        principals=(
            EnginePrincipals(
                engine_broker_sender(engine_provider, identity_broker),
                idp_id=config.auth_idp_id,
            )
            if config.auth_jwt_issuer and identity_broker is not None
            else None
        ),
        delegation_reader=engine_delegation_reader(engine_provider),
        origins=origins,
        task_plan_config=task_plan_config,
        hosted_invocation=hosted_invocation,
        events=log,
        ports=ports,
        executor=executor,
        config=config,
    )
    push = PushDeliveryWorker(authority)
    authority.push = push
    authority.provisioning = provisioning
    authority.connector_prompt = connector_prompt
    return A2AService(
        authority=authority,
        modality=modality,
        push=push,
        router=OrchestratorA2ARouter(
            engine_provider,
            decide=decide,
            feature_schema=feature_schema,
            tenant=_tenant,
            principal=decision_principal or _principal,
            provisioning=provisioning,
            capacity=capacity,
        ),
        harness_decider=_harness_decider(decide, feature_schema, decision_principal),
        principal_kind=_principal_kind,
        card_metadata=card_metadata or A2ACardMetadata(),
        streaming=A2AEventStreams(
            log, authority, buffer_events=stream_buffer_events(config)
        ),
        history=EngineTransitionHistory(authority),
        media_refs=SessionMediaRefStore(engine_provider, config=config),
        config=config,
    )
